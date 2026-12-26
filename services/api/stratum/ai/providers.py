"""Optional official APIs. Off unless configured, enabled, budgeted and approved for each job."""

from __future__ import annotations

import time
from decimal import Decimal
from typing import Any

import httpx

from .. import models as m
from ..config import get_settings
from .ollama import ModelError

ENDPOINTS = {"anthropic": "https://api.anthropic.com/v1/messages", "openai": "https://api.openai.com/v1/chat/completions"}


def configured(provider: str) -> bool:
    s = get_settings()
    return bool({"anthropic": s.anthropic_api_key, "openai": s.openai_api_key}.get(provider))


def cost(model: m.AiModel, input_tokens: int, output_tokens: int) -> Decimal:
    """Prices are entered in GBP per million tokens."""
    if model.input_price is None or model.output_price is None:
        raise ModelError("Enter this model's prices before using it")
    total = (model.input_price * input_tokens + model.output_price * output_tokens) / Decimal(1_000_000)
    return total.quantize(Decimal("0.0001"))


def call(provider: str, model: str, system: str, user: str, max_output: int, client: httpx.Client | None = None) -> dict[str, Any]:
    s = get_settings()
    key = s.anthropic_api_key if provider == "anthropic" else s.openai_api_key
    if key is None:
        raise ModelError("This provider is not configured")
    if provider == "anthropic":
        headers = {"x-api-key": key.get_secret_value(), "anthropic-version": "2023-06-01"}
        body: dict[str, Any] = {"model": model, "max_tokens": max_output, "system": system, "messages": [{"role": "user", "content": user}]}
    else:
        headers = {"Authorization": f"Bearer {key.get_secret_value()}"}
        body = {"model": model, "max_completion_tokens": max_output, "response_format": {"type": "json_object"}, "store": False,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}  # fmt: skip
    started = time.monotonic()
    own = client or httpx.Client(timeout=s.ai_timeout_seconds)
    try:
        reply = own.post(ENDPOINTS[provider], json=body, headers=headers)
    except httpx.HTTPError as exc:
        raise ModelError("The provider could not be reached. Check usage there before trying again") from exc
    finally:
        if client is None:
            own.close()
    if reply.status_code in (401, 403):
        raise ModelError("The provider rejected the API key")
    if not reply.is_success:
        raise ModelError(f"The provider returned an error ({reply.status_code})")
    data = reply.json()
    if provider == "anthropic":
        text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
        usage = data.get("usage", {})
        used, made = usage.get("input_tokens", 0), usage.get("output_tokens", 0)
        stop = data.get("stop_reason")
    else:
        choice = data["choices"][0]
        text = choice["message"].get("content") or ""
        usage = data.get("usage", {})
        used, made = usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0)
        stop = choice.get("finish_reason")
    return {"text": text, "input_tokens": used, "output_tokens": made, "latency_ms": int((time.monotonic() - started) * 1000),
            "refused": stop in ("refusal", "content_filter"), "truncated": stop in ("max_tokens", "length")}  # fmt: skip
