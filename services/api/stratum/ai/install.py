"""Download local models when a person asks for one in Settings."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import time
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx
from sqlalchemy.orm import Session

from .. import models as m
from ..config import get_settings
from ..jobs import Permanent, heartbeat, job
from . import ollama

SPEECH = ("tiny", "base", "small", "medium", "large-v3")
LIBRARY = re.compile(r"(?:[a-z0-9][a-z0-9_-]*/)?[a-z0-9][a-z0-9._-]*(?::[A-Za-z0-9][A-Za-z0-9._-]*)?")


def problem(provider: str, name: str) -> str | None:
    if provider == "whisper":
        return None if name in SPEECH else f"Choose one of these speech models: {', '.join(SPEECH)}"
    if provider != "ollama":
        return "Only local models are downloaded"
    if ollama._remote({"name": name}):
        return "This model runs on ollama.com, not on your server, so Stratum does not use it"
    return None if LIBRARY.fullmatch(name) else "Use a name from the Ollama library, such as qwen2.5:7b"


def speech_folder(name: str) -> Path | None:
    root = get_settings().whisper_model_dir
    return root / name if root else None


def speech_installed() -> list[str]:
    return [n for n in SPEECH if (f := speech_folder(n)) and (f / "model.bin").is_file()]


class _Progress:
    """Save progress at most every two seconds. This is also where a cancelled download stops."""

    def __init__(self, db: Session, row: m.Job):
        self.db, self.row, self.at = db, row, 0.0

    def __call__(self, done: int, total: int, force: bool = False) -> None:
        if force or time.monotonic() - self.at > 2:
            self.at = time.monotonic()
            heartbeat(self.db, self.row, done=done, total=total)


def _language(db: Session, row: m.Job, name: str) -> None:
    progress, parts, finished = _Progress(db, row), {}, False
    try:
        with ollama._client(300) as c, c.stream("POST", "/api/pull", json={"model": name, "stream": True}) as reply:
            if not reply.is_success:
                raise Permanent(f"Ollama refused to download the model ({reply.status_code})")
            for line in reply.iter_lines():
                item = json.loads(line) if line.strip() else {}
                if error := str(item.get("error", "")):
                    raise Permanent(f"Ollama could not find the model “{name}”. Check its exact name" if "not exist" in error or "not found" in error else "Ollama could not download the model. Check its internet access and free disk space")
                if item.get("digest") and item.get("total"):
                    parts[item["digest"]] = (item.get("completed", 0), item["total"])
                    progress(sum(p[0] for p in parts.values()), sum(p[1] for p in parts.values()))
                finished = finished or item.get("status") == "success"
    except (httpx.HTTPError, ValueError) as exc:
        raise RuntimeError("The download from Ollama was interrupted") from exc
    if not finished:
        raise RuntimeError("The download from Ollama was interrupted")
    progress(sum(p[0] for p in parts.values()), sum(p[1] for p in parts.values()), force=True)


def _allowed(url: str) -> bool:
    parts = urlsplit(url)
    host = parts.hostname or ""
    return parts.scheme == "https" and (host == "huggingface.co" or host.endswith((".huggingface.co", ".hf.co")))


def _fetch(client: httpx.Client, url: str, part: Path, tick: Any) -> None:
    digest = None
    for _ in range(5):
        if not _allowed(url):
            raise Permanent("The download was sent to an unexpected address, so it was stopped")
        with client.stream("GET", url) as reply:
            linked = reply.headers.get("x-linked-etag", "").strip('W/"')
            digest = linked if re.fullmatch(r"[0-9a-f]{64}", linked) else digest
            if reply.is_redirect:
                url = urljoin(url, reply.headers["location"])
                continue
            reply.raise_for_status()
            total, done, sha = int(reply.headers.get("content-length", 0)), 0, hashlib.sha256()
            with part.open("wb") as fh:
                for data in reply.iter_bytes(1024 * 1024):
                    fh.write(data)
                    sha.update(data)
                    done += len(data)
                    tick(done, total)
            if total and done != total:
                raise RuntimeError("The download was interrupted")
            if digest and sha.hexdigest() != digest:
                raise RuntimeError("The downloaded file was damaged")
            if part.name.startswith("model.bin") and not digest:
                raise Permanent("The model could not be checked, so it was not installed")
            return
    raise Permanent("The download was redirected too many times")


def _speech(db: Session, row: m.Job, name: str) -> None:
    from ..integrations.base import http

    folder = speech_folder(name)
    if folder is None:
        raise Permanent("The server has no folder for speech models")
    try:
        folder.mkdir(parents=True, exist_ok=True)
        if shutil.disk_usage(folder).free < get_settings().min_free_disk_bytes:
            raise Permanent("There is not enough free disk space for the model")
        progress = _Progress(db, row)
        # model.bin is last: its presence is what marks the model as installed.
        for file in ("config.json", "tokenizer.json", "vocabulary.json" if name == "large-v3" else "vocabulary.txt", "model.bin"):
            if (folder / file).is_file():
                continue
            part = folder / f"{file}.part"
            try:
                with http(60) as c:
                    _fetch(c, f"https://huggingface.co/Systran/faster-whisper-{name}/resolve/main/{file}", part, progress)
                part.replace(folder / file)
            finally:
                part.unlink(missing_ok=True)
    except httpx.HTTPError as exc:
        raise RuntimeError("huggingface.co could not be reached, or stopped answering") from exc
    except OSError as exc:
        raise Permanent("The server cannot write to its folder for speech models. Its disk may be full, or the folder may belong to another user") from exc


@job("ai.install", "maintenance")
def run(db: Session, row: m.Job) -> dict[str, Any]:
    provider, name = row.payload["provider"], row.payload["model"]
    if wrong := problem(provider, name):
        raise Permanent(wrong)
    (_speech if provider == "whisper" else _language)(db, row, name)
    return {"model": name}
