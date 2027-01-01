from datetime import datetime
from hmac import compare_digest
import logging
import os
from typing import Annotated
from uuid import UUID

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
import psycopg
from pydantic import BaseModel

from .config import source_paths
from .persistence import Busy, Unavailable, begin, connect
from .pipeline.etl import pipeline

app = FastAPI(title="MedHub ETL", version="1.0")
logger = logging.getLogger("medhub")
bearer = HTTPBearer(auto_error=False)


class Accepted(BaseModel):
    run_id: UUID


class Status(BaseModel):
    run_id: UUID
    status: str
    stage: str
    started_at: datetime
    finished_at: datetime | None
    version: str | None
    error: str | None
    result: str | None
    sources: dict[str, str]


class Version(BaseModel):
    status: str
    version: str | None
    created_at: datetime | None


def authorize(token: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]):
    expected = os.getenv("MEDHUB_API_TOKEN")
    if not expected or not token or not compare_digest(token.credentials.encode(), expected.encode()):
        raise HTTPException(401, "unauthorized", headers={"WWW-Authenticate": "Bearer"})


class Service:
    def ready(self):
        if not os.getenv("MEDHUB_API_TOKEN"):
            raise Unavailable
        config = source_paths()
        if not all(path.is_file() for path in (config.anmdmr, config.ema, config.fest)):
            raise Unavailable
        with connect() as db:
            db.execute("SELECT id FROM etl_run LIMIT 0")
            db.execute("SELECT version FROM catalog LIMIT 0")

    def start(self):
        self.ready()
        return begin()

    def execute(self, job):
        try:
            pipeline(source_paths(), "load", job)
        except Exception as exc:
            logger.error("run=%s background_error=%s", job[1], type(exc).__name__)

    def read(self, run_id):
        with connect() as db:
            row = db.execute("""SELECT status,stage,started_at,finished_at,version,error,report
                                FROM etl_run WHERE id=%s""", (run_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "unknown_run")
        return row

    def version(self):
        with connect() as db:
            return db.execute("""SELECT version,created_at FROM catalog
                                 WHERE status='published'""").fetchone()


def service():
    return Service()


Backend = Annotated[Service, Depends(service)]
protected = [Depends(authorize)]


@app.exception_handler(Unavailable)
@app.exception_handler(psycopg.Error)
async def unavailable(request: Request, exc: Exception):
    logger.warning("dependency_error=%s", type(exc).__name__)
    return JSONResponse({"detail": "unavailable"}, status_code=503)


@app.exception_handler(Exception)
async def unexpected(request: Request, exc: Exception):
    logger.error("unexpected_error=%s", type(exc).__name__)
    return JSONResponse({"detail": "internal_error"}, status_code=500)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/ready")
def ready(backend: Backend):
    backend.ready()
    return {"status": "ready"}


@app.post("/api/v1/imports", status_code=202, dependencies=protected)
async def start(request: Request, tasks: BackgroundTasks, backend: Backend) -> Accepted:
    if request.query_params:
        raise HTTPException(400, "no_input_expected")
    async for chunk in request.stream():
        if chunk:
            raise HTTPException(400, "no_input_expected")

    try:
        job = await run_in_threadpool(backend.start)
    except Busy:
        raise HTTPException(409, "import_in_progress") from None
    tasks.add_task(backend.execute, job)
    return Accepted(run_id=job[1])


@app.get("/api/v1/imports/{run_id}", dependencies=protected)
def status(run_id: UUID, backend: Backend) -> Status:
    state, stage, started, finished, version, error, report = backend.read(run_id)
    return Status(run_id=run_id, status=state, stage=stage, started_at=started, finished_at=finished,
                  version=version, error=error, result=report.get("result") if state == "succeeded" else None,
                  sources={name: info["sha256"] for name, info in report.get("sources", {}).items()})


@app.get("/api/v1/imports/{run_id}/report", dependencies=protected)
def report(run_id: UUID, backend: Backend) -> dict:
    state, stage, _, _, version, error, data = backend.read(run_id)
    result = {key: data[key] for key in ("version", "contract", "result", "elapsed_seconds", "failed_sources")
              if key in data}
    result.update(run_id=str(run_id), status=state, stage=stage, error=error)
    if version:
        result["version"] = version
    if state != "succeeded":
        result.pop("result", None)
    for section, allowed in (
        ("matching", ("rows", "distinct", "products", "coverage", "rejection_counts", "matches",
                      "identities", "atc_status", "eligible_sms", "fest_identities", "identity_links",
                      "combinations", "formulation_unknown", "dose_comparisons", "composition_diagnostic")),
        ("interactions", ("read", "counts", "codes", "missing", "not_evaluated", "unique_selectors")),
        ("translations", ("distinct", "hits", "batches", "characters", "statuses", "flags",
                          "missing_fields", "required_characters", "requests", "invalidated",
                          "contract", "character_limit", "deferred")),
    ):
        if section in data:
            result[section] = {key: data[section][key] for key in allowed if key in data[section]}
    return result


@app.get("/api/v1/catalog/version", dependencies=protected)
def version(backend: Backend) -> Version:
    row = backend.version()
    if not row:
        return Version(status="unpublished", version=None, created_at=None)
    return Version(status="published", version=row[0], created_at=row[1])
