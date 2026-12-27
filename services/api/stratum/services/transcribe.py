"""Local speech recognition with faster-whisper, plus FFmpeg helpers."""

from __future__ import annotations

import json
import logging
import os
import subprocess  # noqa: S404
import time
from pathlib import Path
from typing import Any

from ..ai import gpu
from ..config import get_settings
from ..db import outside
from ..jobs import Permanent

log = logging.getLogger("stratum.transcribe")
_model: Any = None
_key: tuple[str, str, str] | None = None


def ffmpeg(*args: str, timeout: int = 3600) -> None:
    outside()
    done = subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-protocol_whitelist", "file,pipe", *args], capture_output=True, timeout=timeout, check=False)  # noqa: S603, S607
    if done.returncode:
        raise Permanent("The audio could not be read. The file may be damaged or in an unsupported format")


def probe(path: Path) -> dict[str, Any]:
    outside()
    done = subprocess.run(["ffprobe", "-v", "error", "-protocol_whitelist", "file", "-show_entries", "format=duration:stream=codec_type,sample_rate,channels", "-of", "json", str(path)], capture_output=True, timeout=120, check=False)  # noqa: S603, S607
    data = json.loads(done.stdout or b"{}")
    audio = next((s for s in data.get("streams", []) if s.get("codec_type") == "audio"), None)
    if audio is None:
        raise Permanent("The file has no audio track")
    duration = data.get("format", {}).get("duration")
    return {"duration_ms": int(float(duration) * 1000) if duration else None, "sample_rate": int(audio.get("sample_rate") or 0), "channels": int(audio.get("channels") or 0)}


def normalise(source: Path, target: Path) -> None:
    """Derived 16 kHz mono copy for recognition. The original is never changed."""
    ffmpeg("-i", str(source), "-vn", "-ac", "1", "-ar", "16000", "-af", "loudnorm=I=-18:TP=-2:LRA=11", "-c:a", "flac", str(target))


def installed() -> bool:
    import importlib.util

    return importlib.util.find_spec("faster_whisper") is not None


def unload() -> None:
    global _model, _key
    _model = _key = None


def _load(name: str, device: str, kind: str) -> Any:
    global _model, _key
    if _key != (name, device, kind):
        from faster_whisper import WhisperModel

        unload()
        s = get_settings()
        local = s.whisper_model_dir / name if s.whisper_model_dir else None
        if not local or not (local / "model.bin").is_file():
            raise Permanent(f"The transcription model “{name}” is not installed. Download it in Settings, AI")
        _model = WhisperModel(str(local), device=device, compute_type=kind, cpu_threads=min(6, os.cpu_count() or 4), local_files_only=True)
        _key = (name, device, kind)
    return _model


def _samples(path: Path) -> Any:
    """16 kHz mono samples. FFmpeg decodes, because the library's own decoder breaks with newer versions of PyAV."""
    import numpy as np

    command = ["ffmpeg", "-nostdin", "-v", "error", "-protocol_whitelist", "file,pipe", "-i", str(path), "-vn", "-ac", "1", "-ar", "16000", "-f", "s16le", "-"]
    done = subprocess.run(command, capture_output=True, check=False, timeout=3600)  # noqa: S603
    if done.returncode or not done.stdout:
        raise Permanent("The audio could not be read")
    return np.frombuffer(done.stdout, dtype=np.int16).astype(np.float32) / 32768.0


def _recognise(path: Path, name: str, device: str, kind: str, on_progress: Any) -> dict[str, Any]:
    model = _load(name, device, kind)
    segments, info = model.transcribe(_samples(path), beam_size=5, vad_filter=True, language="en", condition_on_previous_text=False)
    out = []
    for s in segments:  # Work happens here, segment by segment.
        flag = "uncertain" if s.avg_logprob < -1.0 or s.no_speech_prob > 0.6 else None
        out.append({"start_ms": int(s.start * 1000), "end_ms": int(s.end * 1000), "speaker": None, "text": s.text.strip(), "confidence": round(min(1.0, 2.718281828**s.avg_logprob), 3), "flag": flag})
        if on_progress:
            on_progress(out[-1]["end_ms"])
    return {"segments": out, "duration": info.duration, "language": info.language}


def run(path: Path, name: str | None = None, on_progress: Any = None) -> dict[str, Any]:
    if not installed():
        raise Permanent("Transcription is not installed on this worker")
    name = name or get_settings().whisper_model
    info = gpu.status() if get_settings().gpu_enabled else None
    device, kind = ("cuda", gpu.compute_type(info)) if info else ("cpu", "int8")
    started = time.monotonic()
    try:
        result = _recognise(path, name, device, kind, on_progress)
    except RuntimeError as exc:
        if device != "cuda":
            raise
        log.warning("gpu transcription failed; using the processor", extra={"error_type": type(exc).__name__})
        unload()
        device, kind = "cpu", "int8"
        started = time.monotonic()
        result = _recognise(path, name, device, kind, on_progress)
    taken = time.monotonic() - started
    return {**result, "model": f"whisper-{name}", "device": device, "compute_type": kind, "real_time_factor": round(taken / max(result["duration"], 0.1), 3)}
