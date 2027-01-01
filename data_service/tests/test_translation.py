import json
import unittest
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx

from app.interactions import process
from app.translation import Azure, batches, translate, validate, save_review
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
        return Azure(client, "test", "https://example.test", "region")

    def test_batch_and_cache(self):
        calls = []

        def handler(request):
            calls.append(json.loads(request.content))
            self.assertEqual(request.url.params["from"], "nb")
            return httpx.Response(200, json=[{"translations": [{"to": "ro", "text": chr(65+i)}]}
                                             for i in range(len(calls[-1]))])

        azure = self.client(handler)
        result = translate(self.data, self.cache, azure)
        self.assertEqual(len(result.texts), 2)
        self.assertEqual([v.translated for v in result.texts.values()], ["A", "B"])
        item = result.texts[result.fields["r", "consequence"]]
        save_review(self.cache, item.review("fixture", True, datetime.now(timezone.utc)))
        cached = translate(self.data, self.cache, azure)
        self.assertEqual(cached.report["hits"], 2)
        self.assertEqual(len(calls), 1)
        self.assertEqual(cached.texts[result.fields["r", "consequence"]].status, "approved")
        selection = self.data.rules[0]
        self.data.rules[0] = replace(selection, rule=replace(selection.rule, consequence="changed"))
        updated = translate(self.data, self.cache, azure)
        self.assertEqual(updated.report["invalidated"], 1)
        self.assertEqual(updated.texts[updated.fields["r", "consequence"]].status, "automatic")
        self.assertEqual(len(calls), 2)
        self.assertEqual([len(x) for x in batches(["x"] * 1001)], [1000, 1])
        self.assertEqual(len(list(batches(["a" * 50000, "b"]))), 2)

    def test_errors(self):
        for status, attempts in [(401, 1), (429, 3), (503, 3), (200, 1)]:
            with patch("app.translation.sleep") as wait:
                azure = self.client(lambda r: httpx.Response(status, json=[], headers={"Retry-After": "3"}))
                result = translate(self.data, self.cache, azure)
                self.assertEqual(result.report["requests"], attempts)
                self.assertEqual(result.report["statuses"], {"failed": 2})
                self.assertEqual(wait.call_count, attempts - 1)
                if attempts > 1:
                    wait.assert_called_with(3)
        with patch.dict("os.environ", {}, clear=True):
            self.assertIsNone(Azure.configured(None))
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
