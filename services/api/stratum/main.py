from __future__ import annotations

import logging
import re
import time
import uuid

import redis
from fastapi import APIRouter, FastAPI, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text

from . import errors, logs
from .config import get_settings
from .context import Db, finish_idempotent
from .errors import ErrorBody
from .ratelimit import client as redis_client
from .routers import (
    advice,
    ai,
    auth,
    clients,
    documents,
    intake,
    knowledge,
    matters,
    meetings,
    operations,
    settlements,
    sources,
    work,
)

VERSION = "1.0.0"
log = logging.getLogger("stratum.access")
HEADERS = {
    "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY", "Cross-Origin-Resource-Policy": "same-origin",
    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'",
}  # fmt: skip
FRAMEABLE = re.compile(r"/(content|preview\.pdf)$")

health = APIRouter()


@health.get("/health/live", tags=["health"])
def live() -> dict[str, str]:
    return {"status": "ok", "version": VERSION}


@health.get("/health/ready", tags=["health"])
def ready(db: Db, response: Response) -> dict[str, object]:
    checks: dict[str, bool] = {}
    try:
        checks["database"] = db.scalar(text("SELECT count(*) FROM alembic_version")) == 1
    except Exception:
        db.rollback()
        checks["database"] = False
    try:
        checks["redis"] = bool(redis_client().ping())
    except redis.RedisError:
        checks["redis"] = False
    ok = all(checks.values())
    response.status_code = 200 if ok else 503
    return {"status": "ok" if ok else "unavailable", "checks": checks}


def create_app() -> FastAPI:
    s = get_settings()
    s.require_ready()
    logs.configure(s.log_level)
    show = s.environment != "production"
    app = FastAPI(title="Stratum", version=VERSION, openapi_url="/api/v1/openapi.json" if show else None, docs_url="/api/v1/docs" if show else None, redoc_url=None,
                  responses={code: {"model": ErrorBody} for code in (401, 403, 404, 409, 422, 429, 503)})  # fmt: skip

    @app.middleware("http")
    async def frame(request: Request, call_next):
        given = request.headers.get("x-request-id", "")
        request.state.request_id = given if re.fullmatch(r"[A-Za-z0-9-]{8,64}", given) else uuid.uuid4().hex
        started = time.monotonic()
        response = await call_next(request)
        claimed = getattr(request.state, "idempotency", None)
        if claimed:
            body = b"".join([part async for part in response.body_iterator])  # type: ignore[attr-defined]
            await run_in_threadpool(finish_idempotent, claimed, response.status_code, body)
            response = Response(body, response.status_code, dict(response.headers))
        for k, v in HEADERS.items():
            response.headers.setdefault(k, v)
        if FRAMEABLE.search(request.url.path):  # Evidence and PDF previews open inside Stratum's own page only.
            response.headers["X-Frame-Options"] = "SAMEORIGIN"
            response.headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'self'"
        response.headers["X-Request-ID"] = request.state.request_id
        if not request.url.path.startswith("/api/v1/health"):
            route = request.scope.get("route")
            log.info("request", extra={"method": request.method, "route": getattr(route, "path", "unmatched"), "status": response.status_code, "ms": int((time.monotonic() - started) * 1000), "request_id": request.state.request_id})
        return response

    app.add_middleware(CORSMiddleware, allow_origins=s.cors_origins, allow_credentials=False, allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
                       allow_headers=["Authorization", "Content-Type", "If-Match", "Idempotency-Key", "X-Request-ID"], expose_headers=["Content-Disposition", "X-Request-ID"], max_age=600)  # fmt: skip
    errors.install(app)
    api = APIRouter(prefix="/api/v1")
    api.include_router(health)
    for module in (auth, clients, matters, intake, advice, meetings, sources, documents, settlements, knowledge, ai, work, operations):
        api.include_router(module.router)
    app.include_router(api)
    return app


app = create_app()
