from collections import Counter
from contextlib import closing
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
from time import sleep

import httpx

from .interactions import Knowledge

FIELDS = ("consequence", "mechanism", "handling", "situation")
CONTRACT = "azure:3.0:nb:ro:v1"
MAX_TEXTS = 1000
MAX_CHARS = 50000
SIGNALS = re.compile(
    r"[<>≤≥=±~]|[0-9]+(?:[.,][0-9]+)?|[%/×]|(?<=\d)\s*[-–—]\s*(?=\d)|"
    r"\b(?:mg|µg|μg|mcg|g|ml|l|mmol|mol|ie|ui|kg|timer?|døgn|dager?|ganger|"
    r"ore?|zile?|ori|dose|doze|uker?|săptămâni)\b", re.I)


def fingerprint(text: str) -> str:
    return sha256((CONTRACT + "\0" + text).encode()).hexdigest()


def signals(text: str) -> tuple[str, ...]:
    return tuple(s.strip().lower().replace(",", ".") for s in SIGNALS.findall(text))


@dataclass(frozen=True)
class Translation:
    original: str
    translated: str | None = None
    status: str = "absent"
    flags: tuple[str, ...] = ()
    reviewer: str | None = None
    reviewed_at: str | None = None
    reviewed_version: str | None = None

    def review(self, reviewer: str, approved: bool, at: datetime):
        if not reviewer.strip() or not self.translated or not at.tzinfo:
            raise ValueError("invalid_review")
        return replace(self, status="approved" if approved else "rejected",
                       reviewer=reviewer, reviewed_at=at.isoformat(),
                       reviewed_version=fingerprint(self.original))


@dataclass
class Translations:
    texts: dict[str, Translation]
    fields: dict[tuple[str, str], str]
    invalidated: list[tuple[str, str, str]]
    report: dict


def restore(payload: str) -> Translation:
    data = json.loads(payload)
    data["flags"] = tuple(data["flags"])
    return Translation(**data)


def save_review(cache: Path, reviewed: Translation):
    digest = fingerprint(reviewed.original)
    if (reviewed.status not in ("approved", "rejected") or reviewed.reviewed_version != digest
            or not reviewed.reviewer or not reviewed.reviewed_at):
        raise ValueError("invalid_review")
    with closing(sqlite3.connect(cache)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        record = db.execute("SELECT payload FROM translations WHERE digest=?", (digest,)).fetchone()
        if not record or restore(record[0]).translated != reviewed.translated:
            raise ValueError("stale_review")
        db.execute("UPDATE translations SET payload=? WHERE digest=?", (json.dumps(asdict(reviewed)), digest))


def validate(original: str, translated: str) -> Translation:
    flags = []
    if signals(original) != signals(translated):
        flags.append("numeric_or_unit_difference")
    if original.strip() == translated.strip():
        flags.append("unchanged")
    if re.search(r"\d|[<>≤≥]|dose|dosering|frekvens", original, re.I):
        flags.append("review_quantities")
    return Translation(original, translated, "structural_issues" if flags else "automatic", tuple(flags))


def batches(texts):
    batch = []
    size = 0
    for text in texts:
        length = len(text.encode("utf-16-le")) // 2
        if length > MAX_CHARS:
            continue
        if len(batch) == MAX_TEXTS or size + length > MAX_CHARS:
            yield batch
            batch, size = [], 0
        batch.append(text)
        size += length
    if batch:
        yield batch


class Azure:
    def __init__(self, client: httpx.Client, key: str, endpoint: str, region: str = ""):
        self.client = client
        self.endpoint = endpoint.rstrip("/") + "/translate"
        self.headers = {"Ocp-Apim-Subscription-Key": key}
        if region:
            self.headers["Ocp-Apim-Subscription-Region"] = region

    @classmethod
    def configured(cls, client: httpx.Client):
        key = os.getenv("AZURE_TRANSLATOR_KEY")
        endpoint = os.getenv("AZURE_TRANSLATOR_ENDPOINT", "")
        if os.getenv("MEDHUB_TRANSLATION_AUTHORIZED") != "yes" or not key:
            return None
        if not re.fullmatch(r"https://api(?:-[a-z]+)?\.cognitive\.microsofttranslator\.com/?", endpoint):
            return None
        return cls(client, key, endpoint, os.getenv("AZURE_TRANSLATOR_REGION", ""))

    def request(self, texts: list[str], stats: Counter) -> list[str]:
        for attempt in range(3):
            stats["requests"] += 1
            stats["characters"] += sum(map(len, texts))
            delay = 2 ** attempt
            try:
                response = self.client.post(
                    self.endpoint, headers=self.headers, timeout=20, follow_redirects=False,
                    params={"api-version": "3.0", "from": "nb", "to": "ro"},
                    json=[{"Text": t} for t in texts])
            except httpx.TimeoutException:
                error = "timeout"
            except httpx.RequestError:
                raise ValueError("transport") from None
            else:
                if response.status_code == 200:
                    try:
                        data = response.json()
                        if not isinstance(data, list) or len(data) != len(texts):
                            raise ValueError
                        output = []
                        for item in data:
                            translated, = item["translations"]
                            value = translated["text"]
                            if translated["to"] != "ro" or not isinstance(value, str) or not value.strip():
                                raise ValueError
                            output.append(value)
                        return output
                    except (ValueError, KeyError, TypeError):
                        raise ValueError("invalid_response") from None
                error = f"http_{response.status_code}"
                if response.status_code not in (429, 500, 502, 503, 504):
                    raise ValueError(error)
                retry = response.headers.get("Retry-After")
                if retry:
                    if not retry.isdecimal() or int(retry) > 30:
                        raise ValueError(error)
                    delay = max(delay, int(retry))
            if attempt < 2:
                sleep(delay)
        raise ValueError(error)


def translate(knowledge: Knowledge, cache: Path, azure: Azure | None = None) -> Translations:
    fields = {}
    texts = {}
    stats = Counter()
    invalidated = []
    errors = {}
    for selection in knowledge.rules:
        for field in FIELDS:
            value = getattr(selection.rule, field)
            if value is None:
                stats["missing_fields"] += 1
                continue
            digest = fingerprint(value)
            fields[selection.rule.id, field] = digest
            texts[digest] = Translation(value)
    cache.parent.mkdir(parents=True, exist_ok=True)
    required_characters = sum(len(item.original) for item in texts.values())
    with closing(sqlite3.connect(cache)) as db:
        with db:
            db.execute("CREATE TABLE IF NOT EXISTS translations (digest TEXT PRIMARY KEY, payload TEXT)")
            db.execute("CREATE TABLE IF NOT EXISTS fields (rule TEXT, field TEXT, digest TEXT, PRIMARY KEY(rule,field))")
            for digest, text in texts.items():
                record = db.execute("SELECT payload FROM translations WHERE digest=?", (digest,)).fetchone()
                if record:
                    item = restore(record[0])
                    if item.original != text.original or not item.translated:
                        raise ValueError("invalid_cache")
                    texts[digest] = item
                    stats["hits"] += 1
        pending = [v.original for v in texts.values() if not v.translated]
        if azure:
            for batch in batches(pending):
                stats["batches"] += 1
                try:
                    output = azure.request(batch, stats)
                except ValueError as exc:
                    for original in batch:
                        errors[fingerprint(original)] = str(exc)
                    if str(exc) in ("http_401", "http_403"):
                        break
                    continue
                with db:
                    for original, value in zip(batch, output, strict=True):
                        digest = fingerprint(original)
                        item = validate(original, value)
                        db.execute("INSERT OR IGNORE INTO translations VALUES (?,?)",
                                   (digest, json.dumps(asdict(item))))
                        saved = db.execute("SELECT payload FROM translations WHERE digest=?", (digest,)).fetchone()
                        texts[digest] = restore(saved[0])
        with db:
            for (rule, field), digest in fields.items():
                previous = db.execute("SELECT digest FROM fields WHERE rule=? AND field=?", (rule, field)).fetchone()
                if previous and previous[0] != digest:
                    old = db.execute("SELECT payload FROM translations WHERE digest=?", previous).fetchone()
                    if old and json.loads(old[0])["status"] == "approved":
                        invalidated.append((rule, field, previous[0]))
                db.execute("INSERT OR REPLACE INTO fields VALUES (?,?,?)", (rule, field, digest))
    for digest, item in texts.items():
        if not item.translated and azure:
            errors.setdefault(digest, "oversize_or_skipped")
            texts[digest] = replace(item, status="failed")
    report = dict(distinct=len(texts), required_characters=required_characters,
                  hits=stats["hits"], batches=stats["batches"],
                  requests=stats["requests"], characters=stats["characters"],
                  translated=sum(bool(t.translated) for t in texts.values()),
                  missing_fields=stats["missing_fields"], errors=errors,
                  failed_fields=[(rule, field) for (rule, field), digest in fields.items() if digest in errors],
                  invalidated=len(invalidated), statuses=dict(Counter(t.status for t in texts.values())),
                  flags=dict(Counter(flag for t in texts.values() for flag in t.flags)))
    return Translations(texts, fields, invalidated, report)
