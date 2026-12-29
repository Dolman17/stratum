"""One heavy local model at a time (ADR-0005), shared by Ollama and transcription."""

from __future__ import annotations

import csv
import io
import logging
import shutil
import subprocess  # noqa: S404
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from .. import models as m
from ..config import get_settings
from ..jobs import Defer

log = logging.getLogger("stratum.gpu")
NAME = "gpu0"
FIELDS = ("name", "memory.total", "memory.used", "utilization.gpu", "temperature.gpu", "driver_version", "compute_cap")


def status() -> dict[str, Any] | None:
    """Live figures from nvidia-smi, or None when there is no usable NVIDIA GPU."""
    exe = shutil.which("nvidia-smi")
    if not exe:
        return None
    try:
        out = subprocess.run([exe, f"--query-gpu={','.join(FIELDS)}", "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=10, check=True).stdout  # noqa: S603
        row = next(csv.reader(io.StringIO(out), skipinitialspace=True))
        return {
            "name": row[0], "memory_total_mib": int(row[1]), "memory_used_mib": int(row[2]), "utilisation_percent": int(row[3]),
            "temperature_c": int(row[4]), "driver": row[5], "compute_capability": float(row[6]),
        }  # fmt: skip
    except (OSError, subprocess.SubprocessError, StopIteration, ValueError, IndexError):
        return None


def compute_type(info: dict[str, Any] | None) -> str:
    """Pascal (sm_61) has no usable FP16, so only INT8 with FP32 arithmetic is allowed there. GTX 16 cards report FP16 but can
    get it wrong. Speech models are saved as FP16, so for those cards FP32 must be named."""
    if info and "GTX 16" in info.get("name", ""):
        return "int8_float32"
    if info and info["compute_capability"] >= 7.0:
        return "int8_float16"
    return "int8"


def _row(db: Session) -> m.GpuLease:
    db.execute(insert(m.GpuLease).values(name=NAME, token=0).on_conflict_do_nothing())
    row = db.scalar(select(m.GpuLease).where(m.GpuLease.name == NAME).with_for_update().execution_options(populate_existing=True))
    assert row is not None
    return row


def acquire(db: Session, holder: str, workload: str, model: str) -> int:
    from . import ollama

    s = get_settings()
    row = _row(db)
    if row.holder and row.holder != holder and row.expires_at and row.expires_at > m.now():
        busy = row.workload
        db.rollback()
        raise Defer(f"The processor is busy with {busy or 'another job'}", after=10)
    if row.holder and row.holder != holder:
        log.warning("reclaimed a stale lease")
    switching = (row.workload, row.model) != (workload, model)
    row.holder, row.token = holder, row.token + 1
    row.acquired_at, row.expires_at = m.now(), m.now() + timedelta(seconds=s.gpu_lease_seconds)
    row.workload, row.model = workload, model
    token = row.token
    db.commit()
    if switching:
        ollama.unload_all(keep=model if workload != "transcription" else None)
    if s.gpu_enabled:
        info = status()
        # Our own models were just unloaded, so what is left belongs to something Stratum does not control.
        if switching and info and info["memory_used_mib"] > s.gpu_contention_mib and not ollama.loaded():
            release(db, holder)
            raise Defer("Another program is using the GPU", after=60)
    return token


def renew(db: Session, holder: str) -> None:
    row = _row(db)
    if row.holder != holder:
        db.rollback()
        raise Defer("The processor lease was lost", after=10)
    row.expires_at = m.now() + timedelta(seconds=get_settings().gpu_lease_seconds)
    db.commit()


def release(db: Session, holder: str) -> None:
    row = _row(db)
    if row.holder == holder:
        row.holder = row.expires_at = None
    db.commit()


@contextmanager
def lease(db: Session, holder: str, workload: str, model: str) -> Iterator[int]:
    """Hold the lease, renewing it from a side thread so a long model call does not lose it."""
    import threading

    from ..db import new_session

    token = acquire(db, holder, workload, model)
    stop = threading.Event()

    def keep_alive() -> None:
        while not stop.wait(max(5, get_settings().gpu_lease_seconds / 3)):
            try:
                with new_session() as side:
                    renew(side, holder)
            except Exception:
                return

    thread = threading.Thread(target=keep_alive, daemon=True)
    thread.start()
    try:
        yield token
    finally:
        stop.set()
        db.rollback()
        release(db, holder)


def clear_stale(db: Session) -> bool:
    row = _row(db)
    stale = bool(row.holder and row.expires_at and row.expires_at < m.now())
    if stale:
        row.holder = row.expires_at = None
    db.commit()
    return stale
