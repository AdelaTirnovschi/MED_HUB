from dataclasses import asdict
from hashlib import file_digest
import json
import logging
from pathlib import Path
import sqlite3
from time import monotonic
from uuid import uuid4

import httpx
import psycopg
from psycopg.types.json import Jsonb

from ..config import ExtractionConfig
from ..interactions import process
from ..matching import match_catalog
from ..models.extraction import ExtractionError
from ..persistence import begin, digest, load
from ..translation import GoogleTranslator, translate
from .orchestrator import run_extraction

REPORTS = Path(__file__).resolve().parents[2] / "reports"
CONTRACT = "medhub-v4"
logger = logging.getLogger("medhub")


def fingerprints(config: ExtractionConfig):
    hashes = {}
    for name, path in asdict(config).items():
        with path.open("rb") as source:
            hashes[name] = file_digest(source, "sha256").hexdigest()
    return hashes


def error_code(exc: Exception, stage: str) -> str:
    if isinstance(exc, ExtractionError):
        return "extraction_failed"
    if isinstance(exc, psycopg.errors.IntegrityError):
        return "database_integrity"
    if isinstance(exc, psycopg.Error):
        return "database_error"
    if isinstance(exc, sqlite3.Error):
        return "translation_cache_error"
    if isinstance(exc, OSError):
        return "source_io" if stage == "extract" else "file_io"
    if isinstance(exc, ValueError) and str(exc) in (
            "source_changed", "incomplete_extraction", "variant_conflict", "conflicting_source_ids",
            "composition_conflict", "version_conflict", "text_conflict", "translation_conflict",
            "invalid_cache", "invalid_translation_limit"):
        return str(exc)
    return "unexpected_error"


def pipeline(config: ExtractionConfig, stage: str, job=None):
    db, run = job or (begin() if stage == "load" else (None, uuid4()))
    start = monotonic()
    report = {"run_id": str(run), "stage": "extract", "status": "running"}

    def progress(step):
        report["stage"] = step
        report["elapsed_seconds"] = round(monotonic() - start, 3)
        logger.info("run=%s stage=%s seconds=%.2f", run, step, monotonic() - start)
        if db:
            db.execute("UPDATE etl_run SET stage=%s,report=%s WHERE id=%s", (step, Jsonb(report), run))

    try:
        progress("extract")
        try:
            hashes = fingerprints(config)
        except OSError as exc:
            report["failed_sources"] = [name for name, path in asdict(config).items()
                                        if str(path) == exc.filename]
            raise
        result = run_extraction(config)
        batches = {"anmdmr": result.anmdmr, "ema": result.ema, "fest": result.fest}
        sources = {k: dict(filename=b.filename, sha256=hashes[k], declared=[b.member, b.versions])
                   for k, b in batches.items()}
        report["sources"] = sources
        report["extraction"] = {k: dict(read=b.diagnostics.read, accepted=b.diagnostics.accepted,
                                        missing=dict(b.diagnostics.missing), rejected=b.diagnostics.rejections)
                                for k, b in batches.items()}
        if not result.complete:
            report["failed_sources"] = [name for name, batch in batches.items() if batch.diagnostics.rejections]
            raise ValueError("incomplete_extraction")
        version = digest([CONTRACT, hashes])
        report["version"] = version
        report["contract"] = CONTRACT
        progress("match")
        catalog = match_catalog(result)
        report["matching"] = catalog.report
        if stage != "match":
            progress("interactions")
            knowledge = process(catalog, result.fest.records)
            report["interactions"] = knowledge.report
        if stage in ("translate", "load"):
            progress("translate")
            with httpx.Client() as client:
                translations = translate(knowledge, REPORTS / "translations-google-v2.sqlite",
                                         GoogleTranslator.configured(client))
            report["translations"] = translations.report
        if db:
            progress("load")
            with db.transaction():
                created = load(db, run, version, CONTRACT, sources, catalog, knowledge, translations)
                if hashes != fingerprints(config):
                    raise ValueError("source_changed")
                success = dict(report, status="succeeded", result="candidate_created" if created else "version_reused",
                               elapsed_seconds=round(monotonic() - start, 3))
                db.execute("""UPDATE etl_run SET version=%s,status='succeeded',finished_at=now(),report=%s
                              WHERE id=%s""", (version, Jsonb(success), run))
            report = success
        else:
            if hashes != fingerprints(config):
                raise ValueError("source_changed")
            report.update(status="succeeded", result="inspection", elapsed_seconds=round(monotonic() - start, 3))
    except (Exception, KeyboardInterrupt) as exc:
        error = "interrupted" if isinstance(exc, KeyboardInterrupt) else error_code(exc, report["stage"])
        report.update(status="failed", error=error, elapsed_seconds=round(monotonic() - start, 3))
        if error == "unexpected_error":
            logger.error("run=%s stage=%s error=%s", run, report["stage"], error)
        if db:
            try:
                updated = db.execute("""UPDATE etl_run SET status='failed',finished_at=now(),report=%s,error=%s
                                      WHERE id=%s AND status='running'""", (Jsonb(report), error, run))
                if updated.rowcount != 1:
                    report["database_state"] = "unconfirmed"
            except psycopg.Error:
                report["database_state"] = "unconfirmed"
                logger.error("run=%s database_state=unconfirmed", run)
    finally:
        if db:
            db.close()
    logger.info("run=%s stage=%s status=%s seconds=%.2f products=%s rules=%s error=%s",
                run, report["stage"], report["status"], monotonic() - start,
                report.get("matching", {}).get("products", 0),
                report.get("interactions", {}).get("counts", {}).get("relevant", 0), report.get("error"))
    try:
        REPORTS.mkdir(exist_ok=True)
        (REPORTS / f"{run}.json").write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")
    except OSError:
        logger.error("run=%s report_write_failed", run)
        if not db:
            report.update(status="failed", error="report_write_failed")
            report.pop("result", None)
    return report
