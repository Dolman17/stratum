from __future__ import annotations

import asyncio
import logging
import re
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware

from . import errors, logs
from . import health as health_monitor
from .config import get_settings
from .context import finish_idempotent
from .db import WORK, Work, identify
from .errors import ErrorBody
from .readiness import readiness
from .routers import (
    advice,
    ai,
    auth,
    clients,
    documents,
    hearings,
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


# Neither check needs a worker thread or a connection from the pool, so both answer while every request is waiting.
@health.get("/health/live", tags=["health"])
async def live() -> dict[str, str]:
    return {"status": "ok", "version": VERSION}


@health.get("/health/ready", tags=["health"])
async def ready(response: Response) -> dict[str, object]:
    checks = await readiness()
    ok = all(checks.values())
    response.status_code = 200 if ok else 503
    return {"status": "ok" if ok else "unavailable", "checks": checks}


async def keep_reply(claimed: tuple[uuid.UUID, str], status: int, body: bytes, request_id: str) -> None:
    """The change itself is finished by now. If its reply cannot be kept, a repeat is refused rather than done twice."""
    for pause in (0.3, 1, None):
        try:
            return await run_in_threadpool(finish_idempotent, claimed, status, body)
        except Exception as exc:
            if pause is None or not errors.temporary(exc):
                log.error("a reply was not kept for repeats", extra={"request_id": request_id, "error_type": type(exc).__name__})
                return None
            await asyncio.sleep(pause)


@asynccontextmanager
async def running(_: FastAPI) -> AsyncIterator[None]:
    identify("api")
    stop = health_monitor.start(health_monitor.every(health_monitor.CHECK_EVERY, health_monitor.check_dependencies))
    log.info("started", extra={"service": "api"})
    yield
    stop()
    log.info("stopped", extra={"service": "api"})


def create_app() -> FastAPI:
    s = get_settings()
    s.require_ready()
    logs.configure(s.log_level)
    show = s.environment != "production"
    app = FastAPI(title="Stratum", version=VERSION, lifespan=running, openapi_url="/api/v1/openapi.json" if show else None, docs_url="/api/v1/docs" if show else None, redoc_url=None,
                  responses={code: {"model": ErrorBody} for code in (401, 403, 404, 409, 422, 429, 503)})  # fmt: skip

    @app.middleware("http")
    async def frame(request: Request, call_next):
        given = request.headers.get("x-request-id", "")
        request.state.request_id = given if re.fullmatch(r"[A-Za-z0-9-]{8,64}", given) else uuid.uuid4().hex
        started = time.monotonic()
        WORK.set(Work(request.scope, request.state.request_id))
        response = await call_next(request)
        claimed = getattr(request.state, "idempotency", None)
        if claimed:
            body = b"".join([part async for part in response.body_iterator])  # type: ignore[attr-defined]
            await keep_reply(claimed, response.status_code, body, request.state.request_id)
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
                       allow_headers=["Authorization", "Content-Type", "If-Match", "Idempotency-Key", "X-Request-ID"], expose_headers=["Content-Disposition", "Retry-After", "X-Request-ID"], max_age=600)  # fmt: skip
    errors.install(app)
    api = APIRouter(prefix="/api/v1")
    api.include_router(health)
    for module in (auth, clients, matters, intake, advice, meetings, sources, documents, hearings, settlements, knowledge, ai, work, operations):
        api.include_router(module.router)
    app.include_router(api)
    return app


app = create_app()
