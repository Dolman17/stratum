"""Synthetic benchmarks, run on the actual host. Results record the hardware that produced them."""

from __future__ import annotations

import os
import platform
import resource
import threading
import time
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import models as m
from ..config import get_settings
from ..jobs import Permanent, job
from . import gpu, ollama, prompts, verify

SOURCE = (
    "Synthetic record. Alex Example told the manager on 3 March 2026 that the till was short by £40. "
    "Sam Sample said the till balanced when the shift ended at 18:00. The cash policy says that two people must count the till."
)
CASES = {
    "classification": ("intake_triage", "An employee emails: 'I want to raise a formal complaint about my manager shouting at me.' Classify it."),
    "extraction": ("chronology", "List the dated events."),
    "citation": ("answer", "What do the two accounts say about the till, and how do they differ?"),
}
LIVE_TARGET_RTF = 0.5  # Live mode needs audio processed in at most half of real time.


def hardware() -> dict[str, Any]:
    cpu = platform.processor()
    try:
        cpu = next(line.split(":", 1)[1].strip() for line in Path("/proc/cpuinfo").read_text().splitlines() if line.startswith("model name"))
    except (OSError, StopIteration):
        pass
    memory = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") // 1024**2
    return {"cpu": cpu, "threads": os.cpu_count(), "ram_mib": memory, "gpu": gpu.status(), "gpu_enabled": get_settings().gpu_enabled}


class Peak:
    """Samples GPU memory while a model runs."""

    def __enter__(self) -> Peak:
        self.vram, self._stop = 0, threading.Event()
        self._thread = threading.Thread(target=self._watch, daemon=True)
        self._thread.start()
        return self

    def _watch(self) -> None:
        while not self._stop.wait(0.5):
            info = gpu.status()
            if info is None:
                return
            self.vram = max(self.vram, info["memory_used_mib"])

    def __exit__(self, *_: Any) -> None:
        self._stop.set()
        self._thread.join(2)
        self.ram_mib = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024


def language(db: Session, model: str) -> list[m.AiBenchmark]:
    rows = []
    machine = hardware()
    for name, (task, request) in CASES.items():
        user = prompts.user(task, request, f'<source id="S1" title="Synthetic record">\n{SOURCE}\n</source>')
        with Peak() as peak:
            reply = ollama.chat(model, prompts.system("investigator"), user, prompts.SCHEMA, 4096, 800)
        passed, detail = False, ""
        try:
            out, unsupported, _ = verify.check(verify.validate(ollama.parse_json(reply["text"])), {"S1": SOURCE})
            if name == "classification":
                passed = any("griev" in i["text"].lower() for i in out["items"] if i["type"] == "classification")
            elif name == "extraction":
                passed = any(i["type"] == "chronology" and i["supported"] for i in out["items"])
            else:
                passed = any(c["supported"] for c in out["claims"]) and unsupported == 0
        except Exception as exc:
            detail = type(exc).__name__
        seconds = reply["latency_ms"] / 1000
        rows.append(m.AiBenchmark(model=model, task=name, hardware=machine, passed=passed, metrics={
            "latency_ms": reply["latency_ms"], "output_tokens": reply["output_tokens"], "tokens_per_second": round(reply["output_tokens"] / seconds, 1) if seconds else None,
            "peak_vram_mib": peak.vram or None, "worker_peak_ram_mib": peak.ram_mib, "used_cpu": reply["cpu"], "problem": detail or None,
        }))  # fmt: skip
    db.add_all(rows)
    entry = db.scalar(select(m.AiModel).where(m.AiModel.provider == "ollama", m.AiModel.name == model))
    if entry and (vram := max((r.metrics["peak_vram_mib"] or 0) for r in rows)):
        entry.vram_mib = vram
    return rows


def embedding(db: Session, model: str) -> m.AiBenchmark:
    started = time.monotonic()
    with Peak() as peak:
        a, b, c = ollama.embed(model, ["The employee raised a grievance about bullying", "A complaint of harassment was made by a member of staff", "The boiler was serviced in June"])
    dot = lambda x, y: sum(i * j for i, j in zip(x, y, strict=True))  # noqa: E731
    row = m.AiBenchmark(model=model, task="embedding", hardware=hardware(), passed=dot(a, b) > dot(a, c),
                        metrics={"latency_ms": int((time.monotonic() - started) * 1000), "peak_vram_mib": peak.vram or None})  # fmt: skip
    db.add(row)
    return row


def transcription(db: Session, model: str, audio: Path) -> m.AiBenchmark:
    from ..services import transcribe

    with Peak() as peak:
        result = transcribe.run(audio, model)
    row = m.AiBenchmark(model=f"whisper:{model}", task="transcription", hardware=hardware(), passed=result["real_time_factor"] <= LIVE_TARGET_RTF,
                        metrics={"real_time_factor": result["real_time_factor"], "audio_seconds": result["duration"], "device": result["device"],
                                 "compute_type": result["compute_type"], "peak_vram_mib": peak.vram or None, "worker_peak_ram_mib": peak.ram_mib})  # fmt: skip
    db.add(row)
    return row


def live_ready(db: Session) -> tuple[bool, str]:
    model = get_settings().whisper_model
    row = db.scalar(select(m.AiBenchmark).where(m.AiBenchmark.task == "transcription", m.AiBenchmark.model == f"whisper:{model}").order_by(m.AiBenchmark.created_at.desc()).limit(1))
    if row is None:
        return False, "Live transcription has not been benchmarked on this machine"
    if not row.passed:
        return False, f"The last benchmark was too slow for live use (real-time factor {row.metrics['real_time_factor']})"
    return True, f"Real-time factor {row.metrics['real_time_factor']}"


@job("ai.benchmark", "gpu")
def run(db: Session, row: m.Job) -> dict[str, Any]:
    model, provider = row.payload["model"], row.payload["provider"]
    if provider == "whisper":
        path = row.payload.get("audio") or str(get_settings().data_dir / "benchmark" / "speech.wav")
        if not Path(path).is_file():
            raise Permanent("Put a synthetic speech recording at benchmark/speech.wav in the data folder first")
        with gpu.lease(db, f"job:{row.id}", "transcription", model):
            transcription(db, model, Path(path))
            db.commit()
        return {"tasks": 1}
    if not ollama.available() or not ollama.has_model(model):
        raise Permanent("That model is not installed in Ollama")
    entry = db.scalar(select(m.AiModel).where(m.AiModel.provider == "ollama", m.AiModel.name == model))
    with gpu.lease(db, f"job:{row.id}", "language", model):
        if entry and "embedding" in entry.capabilities:
            embedding(db, model)
        else:
            language(db, model)
        db.commit()
    return {"model": model}
