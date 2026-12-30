"""Call the converter: over the internal network in deployment, or as a limited local subprocess."""

from __future__ import annotations

import json
import os
import subprocess  # noqa: S404
import sys
import tempfile
from pathlib import Path
from typing import Any

import httpx

from ..config import get_settings
from .core import ConversionError


def run_local(action: str, path: Path, mime: str) -> bytes:
    timeout = get_settings().extraction_timeout_seconds
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "out"
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": tmp, "TMPDIR": tmp, "LANG": "C.UTF-8"}
        try:
            done = subprocess.run(  # noqa: S603
                [sys.executable, "-I", "-m", "stratum.converter", action, mime, str(path), str(out)],
                capture_output=True, timeout=timeout, env=env, cwd=tmp, check=False,
            )  # fmt: skip
        except subprocess.TimeoutExpired as exc:
            raise ConversionError("The file took too long to process") from exc
        if done.returncode == 3:
            raise ConversionError(done.stderr.decode(errors="replace")[:300])
        if done.returncode or not out.exists():
            raise ConversionError("The file could not be processed safely")
        return out.read_bytes()


def _run(action: str, path: Path, mime: str) -> bytes:
    from ..db import outside  # The converter container runs without a database.

    outside()
    url = get_settings().converter_url
    if not url:
        return run_local(action, path, mime)
    with path.open("rb") as fh:
        reply = httpx.post(f"{url}/{action}", content=fh, headers={"X-Mime": mime}, timeout=get_settings().extraction_timeout_seconds + 10)
    if reply.status_code == 404:  # A converter from an earlier release.
        raise ConversionError("The file converter needs updating before it can read this file")
    if reply.status_code == 422:
        raise ConversionError(reply.text[:300])
    reply.raise_for_status()
    return reply.content


def extract(path: Path, mime: str) -> list[dict[str, Any]]:
    return json.loads(_run("extract", path, mime))


def unpack(path: Path, mime: str) -> bytes:
    return _run("unpack", path, mime)


def recognise(path: Path, mime: str, pages: list[int]) -> list[dict[str, Any]]:
    """Text recognition for a few pages at a time, so that a long scan never meets the time limit of one call."""
    return json.loads(_run("ocr:" + ",".join(map(str, pages)), path, mime))


def picture(path: Path, page: int) -> bytes:
    return _run(f"page:{page}", path, "application/pdf")


def to_pdf(path: Path, mime: str) -> bytes:
    return _run("pdf", path, mime)
