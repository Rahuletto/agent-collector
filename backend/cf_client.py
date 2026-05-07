"""Cloudflare Workers AI client. The single entry point for every LLM call.

Why one shared client (per AGENTS.md): every call is logged to `cf_calls` for
the cost report and evolution-report reproducibility. If anyone bypasses this
and calls httpx directly, those calls vanish from the audit trail.

Endpoint: CF's OpenAI-compatible v1 endpoint. We use this (not the native
/ai/run/{model} endpoint) because Vapi's custom-llm provider expects OpenAI
shape, and using one response parser everywhere is simpler.

  POST https://api.cloudflare.com/client/v4/accounts/{ACCOUNT_ID}/ai/v1/chat/completions
  Authorization: Bearer {CF_API_TOKEN}
"""

from __future__ import annotations

import time
from typing import Any

import httpx

from backend import config
from backend.db.connection import get_db

# Model aliases. Change a model here, nowhere else.
# Using free-tier friendly models
MODELS: dict[str, str] = {
    "agent":     "@cf/qwen/qwen2.5-coder-32b-instruct",  # Free, capable
    "voice":     "@cf/qwen/qwen1.5-7b-chat-awq",          # Cheap, fast
    "simulator": "@cf/qwen/qwen2.5-coder-32b-instruct",  # Good reasoning
    "evaluator": "@cf/qwen/qwen2.5-coder-32b-instruct",  # Evaluation
    "meta":      "@cf/qwen/qwen2.5-coder-32b-instruct",  # Meta-evaluation
    "promptgen": "@cf/qwen/qwen2.5-coder-32b-instruct",  # Prompt generation
}


class CFError(RuntimeError):
    """Raised when CF Workers AI returns a non-2xx or an unexpected payload."""


def _endpoint(account_id: str) -> str:
    return f"https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/v1/chat/completions"


def _log(
    *,
    model: str,
    alias: str,
    purpose: str,
    latency_ms: int,
    prompt_chars: int,
    output_chars: int,
    ok: bool,
    error: str | None,
) -> None:
    """Persist one row in cf_calls. Never raises — logging must not break the call site."""
    try:
        with get_db() as db:
            db.execute(
                "INSERT INTO cf_calls (model, alias, purpose, latency_ms, prompt_chars, output_chars, ok, error) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (model, alias, purpose, latency_ms, prompt_chars, output_chars, 1 if ok else 0, error),
            )
    except Exception:  # noqa: BLE001 — logging is best-effort
        pass


def call_cf_ai(
    alias: str,
    messages: list[dict[str, str]],
    *,
    purpose: str,
    temperature: float = 0.7,
    max_tokens: int = 512,
    timeout_s: float = 60.0,
) -> str:
    """Send a chat-completions request and return the assistant text.

    Args:
        alias: one of the keys in MODELS.
        messages: OpenAI-shape messages [{role, content}, ...].
        purpose: short tag (e.g. 'assessment_turn', 'compliance_judge') used in cost log.
        temperature: forwarded to CF.
        max_tokens: forwarded to CF as max_tokens.
        timeout_s: HTTP timeout per call.

    Raises:
        KeyError: alias not in MODELS.
        CFError: non-2xx response or unexpected payload shape.
        RuntimeError: env vars missing (via require_cf).
    """
    if alias not in MODELS:
        raise KeyError(f"unknown CF model alias: {alias!r}; known: {list(MODELS)}")

    account_id, api_token = config.require_cf()
    model = MODELS[alias]
    url = _endpoint(account_id)
    body: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": False,
    }
    headers = {
        "Authorization": f"Bearer {api_token}",
        "Content-Type": "application/json",
    }

    prompt_chars = sum(len(m.get("content", "")) for m in messages)
    started = time.monotonic()
    try:
        resp = httpx.post(url, headers=headers, json=body, timeout=timeout_s)
    except httpx.HTTPError as e:
        latency_ms = int((time.monotonic() - started) * 1000)
        _log(model=model, alias=alias, purpose=purpose, latency_ms=latency_ms,
             prompt_chars=prompt_chars, output_chars=0, ok=False, error=str(e)[:500])
        raise CFError(f"network error talking to CF: {e}") from e

    latency_ms = int((time.monotonic() - started) * 1000)

    if resp.status_code >= 400:
        snippet = resp.text[:500]
        _log(model=model, alias=alias, purpose=purpose, latency_ms=latency_ms,
             prompt_chars=prompt_chars, output_chars=0, ok=False,
             error=f"HTTP {resp.status_code}: {snippet}")
        raise CFError(f"CF returned {resp.status_code}: {snippet}")

    try:
        data = resp.json()
        text = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, ValueError) as e:
        _log(model=model, alias=alias, purpose=purpose, latency_ms=latency_ms,
             prompt_chars=prompt_chars, output_chars=0, ok=False,
             error=f"unexpected payload: {str(e)[:200]}")
        raise CFError(f"unexpected CF payload shape: {e}") from e

    _log(model=model, alias=alias, purpose=purpose, latency_ms=latency_ms,
         prompt_chars=prompt_chars, output_chars=len(text), ok=True, error=None)
    return text
