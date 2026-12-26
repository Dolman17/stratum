from __future__ import annotations

import logging
import traceback

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel
from sqlalchemy.exc import DataError, IntegrityError, StatementError
from sqlalchemy.orm.exc import StaleDataError
from starlette.exceptions import HTTPException

log = logging.getLogger("stratum")


class ErrorBody(BaseModel):
    code: str
    message: str
    request_id: str
    field_errors: dict[str, str] = {}


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, field_errors: dict[str, str] | None = None):
        super().__init__(message)
        self.status, self.code, self.message, self.field_errors = status, code, message, field_errors or {}


def not_found() -> ApiError:
    return ApiError(404, "not_found", "That record does not exist or you do not have access to it")


def invalid(message: str, **fields: str) -> ApiError:
    return ApiError(422, "invalid", message, fields)


def conflict(code: str, message: str) -> ApiError:
    return ApiError(409, code, message)


def _reply(request: Request, status: int, code: str, message: str, fields: dict[str, str] | None = None):
    rid = getattr(request.state, "request_id", "")
    headers = {"Retry-After": "60"} if status == 429 else None
    return JSONResponse(
        {"code": code, "message": message, "request_id": rid, "field_errors": fields or {}}, status, headers=headers
    )


HTTP_CODES = {401: "unauthenticated", 403: "forbidden", 404: "not_found", 405: "method_not_allowed"}


def install(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def _api(request: Request, exc: ApiError):
        return _reply(request, exc.status, exc.code, exc.message, exc.field_errors)

    @app.exception_handler(HTTPException)
    async def _http(request: Request, exc: HTTPException):
        return _reply(request, exc.status_code, HTTP_CODES.get(exc.status_code, "error"), str(exc.detail))

    @app.exception_handler(RequestValidationError)
    async def _validation(request: Request, exc: RequestValidationError):
        fields = {".".join(str(p) for p in e["loc"][1:]) or "body": e["msg"] for e in exc.errors()}
        return _reply(request, 422, "invalid", "Some fields need attention", fields)

    from .context import Replay

    @app.exception_handler(Replay)
    async def _replay(request: Request, exc: Replay):
        return Response(exc.body, exc.status, {"Content-Type": "application/json", "Idempotent-Replay": "true"})

    @app.exception_handler(StaleDataError)
    async def _stale(request: Request, exc: StaleDataError):
        return _reply(request, 409, "version_conflict", "This record was changed elsewhere. Reload and try again")

    @app.exception_handler(IntegrityError)
    async def _integrity(request: Request, exc: IntegrityError):
        name = getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
        log.warning("integrity error", extra={"constraint": name})
        return _reply(request, 409, "conflict", "This change conflicts with existing records")

    @app.exception_handler(DataError)
    async def _data(request: Request, exc: DataError):
        log.warning("value refused by the database")
        return _reply(request, 422, "invalid", "A value contains characters or numbers that cannot be stored")

    @app.exception_handler(StatementError)
    async def _statement(request: Request, exc: StatementError):
        if isinstance(exc.orig, LookupError):  # A choice column was given a value outside its list.
            return _reply(request, 422, "invalid", "A field has a value that is not one of the choices")
        return await _any(request, exc)

    @app.exception_handler(Exception)
    async def _any(request: Request, exc: Exception):
        # The type is logged, not the message: messages can contain client content.
        frames = [f"{f.name}:{f.lineno}" for f in traceback.extract_tb(exc.__traceback__)[-6:]]
        log.error("unhandled error: %s at %s", type(exc).__name__, " > ".join(frames))
        return _reply(request, 500, "internal", "Something went wrong. The request ID identifies it in the logs")

