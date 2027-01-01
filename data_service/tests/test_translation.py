import json
from hashlib import sha256
import unittest
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx

from app.interactions import process
from app.translation import GoogleTranslator, batches, fingerprint, request_body, translate, validate, save_review
from test_interactions import knowledge


class TranslationTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.cache = Path(temp.name) / "cache.db"
        self.data = process(*knowledge())

    def client(self, handler):
        client = httpx.Client(transport=httpx.MockTransport(handler))
        self.addCleanup(client.close)
        with patch.dict("os.environ", {"GOOGLE_TRANSLATION_API_KEY": "test-key",
                                      "MEDHUB_TRANSLATION_AUTHORIZED": "yes"}, clear=True):
            return GoogleTranslator.configured(client)

    def test_batch_and_cache(self):
        calls = []

        def handler(request):
            calls.append(json.loads(request.content))
            self.assertEqual(str(request.url), "https://translation.googleapis.com/language/translate/v2")
            self.assertEqual(request.headers["x-goog-api-key"], "test-key")
            self.assertNotIn(b"test-key", request.content)
            self.assertEqual(calls[-1], {"q": calls[-1]["q"], "source": "no", "target": "ro",
                                         "format": "text", "model": "nmt"})
            return httpx.Response(200, json={"data": {"translations": [
                {"translatedText": chr(65+i)} for i in range(len(calls[-1]["q"]))]}})

        google = self.client(handler)
        result = translate(self.data, self.cache, google)
        self.assertEqual(calls[0]["q"], ["text", "context"])
        self.assertEqual(len(result.texts), 2)
        self.assertEqual([v.translated for v in result.texts.values()], ["A", "B"])
        item = result.texts[result.fields["r", "consequence"]]
        save_review(self.cache, item.review("fixture", True, datetime.now(timezone.utc)))
        cached = translate(self.data, self.cache, google)
        self.assertEqual(cached.report["hits"], 2)
        self.assertEqual(len(calls), 1)
        self.assertEqual(cached.texts[result.fields["r", "consequence"]].status, "approved")
        selection = self.data.rules[0]
        self.data.rules[0] = replace(selection, rule=replace(selection.rule, consequence="changed"))
        updated = translate(self.data, self.cache, google)
        self.assertEqual(updated.report["invalidated"], 1)
        self.assertEqual(updated.texts[updated.fields["r", "consequence"]].status, "automatic")
        self.assertEqual(len(calls), 2)
        self.assertEqual([len(x) for x in batches(["x"] * 129)], [128, 1])
        self.assertEqual(list(batches(["a" * 5000, "b"])), [["a" * 5000], ["b"]])
        self.assertEqual(list(batches(["a" * 5001, "b"])), [["a" * 5001], ["b"]])
        self.assertEqual(result.report["characters"], 11)

    def test_errors(self):
        for status, attempts in [(401, 1), (429, 3), (503, 3), (200, 1)]:
            with patch("app.translation.sleep") as wait:
                google = self.client(lambda r: httpx.Response(status, json=[], headers={"Retry-After": "3"}))
                result = translate(self.data, self.cache, google)
                self.assertEqual(result.report["requests"], attempts)
                self.assertEqual(result.report["characters"], 11 * attempts)
                self.assertEqual(result.report["statuses"], {"failed": 2})
                self.assertEqual(wait.call_count, attempts - 1)
                if attempts > 1:
                    wait.assert_called_with(3)
        with patch.dict("os.environ", {}, clear=True):
            self.assertIsNone(GoogleTranslator.configured(None))
        self.assertEqual(translate(self.data, self.cache).report["statuses"], {"absent": 2})

    def test_signals(self):
        for text in ("<2,5-4 mg", ">2,5-4 g", ">2,5-5 mg", ">2,5 mg"):
            self.assertIn("numeric_or_unit_difference", validate(">2.5-4 mg", text).flags)
        self.assertEqual(validate("2.5 mg", "2,5 mg").flags, ("review_quantities",))

    def test_timeout_and_exact_original(self):
        def timeout(request):
            raise httpx.ReadTimeout("timeout")

        with patch("app.translation.sleep") as wait:
            result = translate(self.data, self.cache, self.client(timeout))
        self.assertEqual(result.report["requests"], 3)
        self.assertEqual(wait.call_count, 2)
        self.assertEqual(set(result.report["errors"].values()), {"timeout"})
        self.assertEqual(result.report["required_characters"], sum(len(t.original) for t in result.texts.values()))
        self.assertTrue(all(t.translated is None for t in result.texts.values()))

    def test_limit_and_authorization(self):
        env = {"GOOGLE_TRANSLATION_API_KEY": "test-key", "MEDHUB_TRANSLATION_AUTHORIZED": "yes"}
        with patch.dict("os.environ", env, clear=True):
            self.assertEqual(GoogleTranslator.configured(None).limit, 5000)
            for raw in ("0", "-1", "1.5", "", "invalid"):
                with patch.dict("os.environ", MEDHUB_TRANSLATION_MAX_CHARS=raw):
                    self.assertRaisesRegex(ValueError, "invalid_translation_limit", GoogleTranslator.configured, None)
            with patch.dict("os.environ", MEDHUB_TRANSLATION_AUTHORIZED="no"):
                self.assertIsNone(GoogleTranslator.configured(None))
            with patch.dict("os.environ", GOOGLE_TRANSLATION_API_KEY=" "):
                self.assertIsNone(GoogleTranslator.configured(None))

    def test_retry_budget(self):
        google = self.client(lambda r: httpx.Response(429, json={"error": "test-key"}))
        google.limit = 22
        with patch("app.translation.sleep"):
            result = translate(self.data, self.cache, google)
        self.assertEqual(result.report["requests"], 2)
        self.assertEqual(result.report["characters"], 22)
        self.assertEqual(set(result.report["errors"].values()), {"character_limit"})
        self.assertNotIn("test-key", str(result.report))

    def test_sample_and_cache(self):
        def handler(request):
            self.assertEqual(json.loads(request.content)["q"], ["text"])
            return httpx.Response(200, json={"data": {"translations": [{"translatedText": "A"}]}})

        google = self.client(handler)
        google.limit = 4
        result = translate(self.data, self.cache, google)
        self.assertEqual(result.report["deferred"], 1)
        self.assertEqual(result.report["statuses"], {"automatic": 1, "absent": 1})
        cached = translate(self.data, self.cache, google)
        self.assertEqual(cached.report["hits"], 1)
        self.assertEqual(cached.report["requests"], 0)

    def test_body_bytes_and_oversize(self):
        overhead = len(request_body([""]))
        exact = "😀" * ((100000 - overhead) // 4) + "x" * ((100000 - overhead) % 4)
        self.assertEqual(len(request_body([exact])), 100000)
        self.assertEqual(list(batches([exact, exact + "x", "a"])), [[exact], ["a"]])
        escaped = "\n" * 50000
        selection = self.data.rules[0]
        self.data.rules[0] = replace(selection, rule=replace(selection.rule, consequence=escaped))
        google = self.client(lambda r: httpx.Response(200, json={"data": {"translations": [
            {"translatedText": "A"}, {"translatedText": "B"}]}}))
        google.limit = 100000
        result = translate(self.data, self.cache, google)
        self.assertEqual(result.report["errors"], {fingerprint(escaped): "oversize"})
        self.assertEqual(result.report["characters"], 11)

    def test_contract_isolation(self):
        old = sha256(b"azure:3.0:nb:ro:v1\0text").hexdigest()
        self.assertNotEqual(fingerprint("text"), old)
        self.assertNotEqual(fingerprint("text"), fingerprint("text "))

    def test_full_batch_limit(self):
        calls = []

        def handler(request):
            calls.append(request.content)
            return httpx.Response(200, json={"data": {"translations": [
                {"translatedText": "A"} for _ in json.loads(request.content)["q"]]}})

        google = self.client(handler)
        google.limit = 10
        for i, selection in enumerate(self.data.rules):
            self.data.rules[i] = replace(selection, rule=replace(selection.rule, consequence="a" * 11,
                                                               handling="a" * 11))
        result = translate(self.data, self.cache, google)
        self.assertEqual(result.report["characters"], 7)
        self.assertEqual(result.report["deferred"], 1)
        self.assertEqual(json.loads(calls[0])["q"], ["context"])

    def test_response_shape(self):
        for result in ([], [{"translatedText": ""}, {"translatedText": "B"}],
                       [{"translatedText": "A"}], [{"text": "A"}, {"translatedText": "B"}]):
            google = self.client(lambda r: httpx.Response(200, json={"data": {"translations": result}}))
            output = translate(self.data, self.cache, google)
            self.assertEqual(set(output.report["errors"].values()), {"invalid_response"})
