"""Structured logs. Only allowlisted fields are written, and secret-shaped text is masked."""

from __future__ import annotations

import json
import logging
import re
import sys
import threading
import time
from datetime import UTC, datetime

FIELDS = ("request_id", "method", "path", "route", "status", "ms", "job_id", "job_kind", "queue", "constraint", "provider", "error_type",
          "service", "component", "state", "duration_s", "pool_in_use", "pool_capacity", "wait_ms", "held_ms", "ref")
PATTERNS = [
    re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{8,}"),
    re.compile(r"(?i)\b(access_token|refresh_token|client_secret|password|api[_-]?key|code|token)\b(\"?\s*[=:]\s*\"?)[^\s\"&,}]+"),
    re.compile(r"\b(sk-[A-Za-z0-9_-]{12,}|ya29\.[A-Za-z0-9_-]+)"),
    re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"),
]


def redact(text: str) -> str:
    text = PATTERNS[0].sub(r"\1 [redacted]", text)
    text = PATTERNS[1].sub(r"\1\2[redacted]", text)
    text = PATTERNS[2].sub("[redacted]", text)
    return PATTERNS[3].sub("[email]", text)


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        out = {
            "ts": datetime.now(UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": redact(record.getMessage()),
        }
        for name in FIELDS:
            if hasattr(record, name):
                value = getattr(record, name)
                out[name] = redact(value) if isinstance(value, str) else value
        if record.exc_info and record.exc_info[0]:
            out["error_type"] = record.exc_info[0].__name__
        return json.dumps(out, default=str)


_last: dict[str, float] = {}
_guard = threading.Lock()


def sometimes(key: str, seconds: float) -> bool:
    """True at most once in this many seconds for each key, so that a failure does not flood the log. Keys are fixed words, so this stays small."""
    now = time.monotonic()
    with _guard:
        if key in _last and now - _last[key] < seconds:
            return False
        _last[key] = now
        return True


def configure(level: str = "INFO") -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)
    for noisy in ("httpx", "httpx2", "httpcore", "uvicorn.access"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
