from dataclasses import asdict
from hashlib import file_digest
import json
import logging
from pathlib import Path
from time import monotonic
from uuid import uuid4

import httpx
from psycopg.types.json import Jsonb

from ..config import ExtractionConfig
from ..interactions import process
from ..matching import match_catalog
from ..persistence import begin, digest, load
from ..translation import Azure, translate
from .orchestrator import run_extraction

REPORTS = Path(__file__).resolve().parents[2] / "reports"
CONTRACT = "medhub-v1"
logger = logging.getLogger("medhub")


def fingerprints(config: ExtractionConfig):
    hashes = {}
    for name, path in asdict(config).items():
        with path.open("rb") as source:
            hashes[name] = file_digest(source, "sha256").hexdigest()
    return hashes


def pipeline(config: ExtractionConfig, stage: str, job=None):
    db, run = job or (begin() if stage == "load" else (None, uuid4()))
    start = monotonic()
    report = {"run_id": str(run), "stage": "extract", "status": "running"}

    def progress(step):
        report["stage"] = step
        logger.info("run=%s stage=%s seconds=%.2f", run, step, monotonic() - start)
        if db:
            db.execute("UPDATE etl_run SET stage=%s,report=%s WHERE id=%s", (step, Jsonb(report), run))

    try:
        hashes = fingerprints(config)
        result = run_extraction(config)
        batches = {"anmdmr": result.anmdmr, "ema": result.ema, "fest": result.fest}
        sources = {k: dict(filename=b.filename, sha256=hashes[k], declared=[b.member, b.versions])
                   for k, b in batches.items()}
        report["sources"] = sources
        report["extraction"] = {k: dict(read=b.diagnostics.read, accepted=b.diagnostics.accepted,
                                        missing=dict(b.diagnostics.missing), rejected=b.diagnostics.rejections)
                                for k, b in batches.items()}
        if not result.complete:
            raise ValueError("incomplete_extraction")
        version = digest([CONTRACT, hashes])
        report["version"] = version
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
                translations = translate(knowledge, REPORTS / "translations.sqlite", Azure.configured(client))
            report["translations"] = translations.report
        if db:
            progress("load")
            with db.transaction():
                created = load(db, run, version, CONTRACT, sources, catalog, knowledge, translations)
                if hashes != fingerprints(config):
                    raise ValueError("source_changed")
                success = dict(report, status="succeeded", result="candidate_created" if created else "version_reused")
                db.execute("""UPDATE etl_run SET version=%s,status='succeeded',finished_at=now(),report=%s
                              WHERE id=%s""", (version, Jsonb(success), run))
            report = success
        else:
            if hashes != fingerprints(config):
                raise ValueError("source_changed")
            report.update(status="succeeded", result="inspection")
    except Exception as exc:
        error = type(exc).__name__
        if isinstance(exc, ValueError) and str(exc) in ("source_changed", "incomplete_extraction",
                "variant_identity_unknown", "variant_conflict", "conflicting_source_ids", "composition_conflict"):
            error = str(exc)
        report.update(status="failed", error=error)
        if db:
            db.execute("""UPDATE etl_run SET status='failed',finished_at=now(),report=%s,error=%s
                          WHERE id=%s AND status='running'""", (Jsonb(report), error, run))
    finally:
        if db:
            db.close()
    logger.info("run=%s stage=%s status=%s seconds=%.2f products=%s rules=%s error=%s",
                run, report["stage"], report["status"], monotonic() - start,
                report.get("matching", {}).get("products", 0),
                report.get("interactions", {}).get("counts", {}).get("relevant", 0), report.get("error"))
    REPORTS.mkdir(exist_ok=True)
    (REPORTS / f"{run}.json").write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")
    return report
