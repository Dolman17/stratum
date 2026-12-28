"""Client for a local Ollama server."""

from __future__ import annotations

import json
import time
from typing import Any
from urllib.parse import urlsplit

import httpx

from .. import connections
from ..config import get_settings
from ..db import outside


class OutOfMemory(Exception):
    pass


class ModelError(Exception):
    pass


def _client(timeout: float) -> httpx.Client:
    # Local service: proxies from the environment must not see this traffic.
    url, source = connections.ollama_url()
    if source == "app" and not connections.own_network(urlsplit(url).hostname or ""):
        raise httpx.ConnectError("The address of Ollama is no longer on your own network")
    outside()
    return httpx.Client(base_url=url, timeout=timeout, trust_env=False)


def _get(path: str) -> dict[str, Any] | None:
    try:
        with _client(3) as c:
            reply = c.get(path)
            reply.raise_for_status()
            return reply.json()
    except (httpx.HTTPError, ValueError):
        return None


def available() -> bool:
    return _get("/api/version") is not None


def _remote(item: dict[str, Any]) -> bool:
    """Ollama can also list models that run on ollama.com. Using one would send client text out, so to Stratum they do not exist."""
    tag = str(item.get("name", "")).rpartition(":")[2]
    return bool(item.get("remote_host") or item.get("remote_model")) or tag == "cloud" or tag.endswith("-cloud")


def installed() -> list[dict[str, Any]]:
    return [x for x in (_get("/api/tags") or {}).get("models", []) if not _remote(x)]


def _same(a: str, b: str) -> bool:
    full = lambda n: n if ":" in n else n + ":latest"  # noqa: E731
    return full(a) == full(b)


def has_model(name: str) -> bool:
    return any(_same(x["name"], name) for x in installed())


def loaded() -> list[dict[str, Any]]:
    return (_get("/api/ps") or {}).get("models", [])


def unload_all(keep: str | None = None) -> None:
    for item in loaded():
        if keep and _same(item["name"], keep):
            continue
        try:
            with _client(30) as c:
                c.post("/api/generate", json={"model": item["name"], "keep_alive": 0})
        except httpx.HTTPError:
            pass


def _raise(reply: httpx.Response) -> None:
    if reply.is_success:
        return
    try:
        message = str(reply.json().get("error", ""))
    except ValueError:
        message = reply.text
    if "memory" in message.lower() or "cuda error" in message.lower():
        raise OutOfMemory("The model did not fit in memory")
    raise ModelError(f"The local model returned an error ({reply.status_code})")


def _options(num_ctx: int | None = None, cpu: bool = False, predict: int | None = None) -> dict[str, Any]:
    # No num_thread: Ollama counts the physical cores itself. One thread too many made a small model over 25 times slower in testing.
    out: dict[str, Any] = {"temperature": 0.1, "seed": 7}
    if num_ctx:
        out["num_ctx"] = num_ctx
    if predict:
        out["num_predict"] = predict
    if cpu or not get_settings().gpu_enabled:
        out["num_gpu"] = 0
    return out


def with_cpu_fallback(call: Any) -> tuple[Any, bool]:
    """Try the GPU, then the CPU after an out-of-memory error. Returns (result, used_cpu)."""
    if not get_settings().gpu_enabled:
        return call(True), True
    try:
        return call(False), False
    except OutOfMemory:
        unload_all()
        return call(True), True


def embed(model: str, texts: list[str]) -> list[list[float]]:
    def call(cpu: bool) -> list[list[float]]:
        with _client(get_settings().ai_timeout_seconds) as c:
            reply = c.post("/api/embed", json={"model": model, "input": texts, "truncate": True, "options": _options(cpu=cpu), "keep_alive": "2m"})
        _raise(reply)
        vectors = reply.json()["embeddings"]
        if len(vectors) != len(texts) or any(len(v) != get_settings().embedding_dimensions for v in vectors):
            raise ModelError("The embedding model returned vectors of the wrong size")
        return vectors

    return with_cpu_fallback(call)[0]


def chat(model: str, system: str, user: str, schema: dict[str, Any], num_ctx: int, max_output: int) -> dict[str, Any]:
    started = time.monotonic()

    def call(cpu: bool) -> dict[str, Any]:
        body = {
            "model": model, "stream": False, "format": schema, "options": _options(num_ctx, cpu, max_output), "keep_alive": "2m", "think": False,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        }  # fmt: skip
        with _client(get_settings().ai_timeout_seconds) as c:
            reply = c.post("/api/chat", json=body)
            if reply.status_code == 400 and "think" in reply.text:
                body.pop("think")
                reply = c.post("/api/chat", json=body)
        _raise(reply)
        return reply.json()

    try:
        data, cpu = with_cpu_fallback(call)
    except httpx.TimeoutException as exc:
        raise ModelError("The local model took too long") from exc
    except httpx.HTTPError as exc:
        raise ModelError("The local AI service is not reachable") from exc
    return {
        "text": data["message"]["content"], "input_tokens": data.get("prompt_eval_count", 0), "output_tokens": data.get("eval_count", 0),
        "latency_ms": int((time.monotonic() - started) * 1000), "cpu": cpu, "truncated": data.get("done_reason") == "length",
    }  # fmt: skip


def parse_json(text: str) -> Any:
    text = text.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[-1].rsplit("```", 1)[0]
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise ValueError("No JSON object")
    return json.loads(text[start : end + 1])
