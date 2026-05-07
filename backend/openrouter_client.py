"""OpenRouter fallback client for simulator-only use.

This module exists as an escape hatch when CF Workers AI is unavailable.
Per project rules, production agents must continue to use `cf_client.py`.
"""

from __future__ import annotations

from typing import Any

import httpx

from backend import config

OPENROUTER_ENDPOINT = "https://openrouter.ai/api/v1/chat/completions"
OPENROUTER_MODEL = "meta-llama/llama-3.1-8b-instruct:free"


class OpenRouterError(RuntimeError):
    """Raised when OpenRouter fails or returns an unexpected payload."""


def call_openrouter_simulator(
    messages: list[dict[str, str]],
    *,
    purpose: str,
    temperature: float = 0.7,
    max_tokens: int = 512,
    timeout_s: float = 60.0,
) -> str:
    """Call OpenRouter for simulator traffic only.

    Args:
        messages: OpenAI-compatible messages payload.
        purpose: Caller-provided tag for observability at the call site.
        temperature: Generation temperature.
        max_tokens: Max tokens in completion.
        timeout_s: HTTP timeout.
    """
    del purpose  # Kept to mirror cf_client signature at call sites.
    api_key = config.require_openrouter()
    body: dict[str, Any] = {
        "model": OPENROUTER_MODEL,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    try:
        resp = httpx.post(OPENROUTER_ENDPOINT, headers=headers, json=body, timeout=timeout_s)
    except httpx.HTTPError as e:
        raise OpenRouterError(f"network error talking to OpenRouter: {e}") from e

    if resp.status_code >= 400:
        raise OpenRouterError(f"OpenRouter returned {resp.status_code}: {resp.text[:500]}")

    try:
        data = resp.json()
        return data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, ValueError) as e:
        raise OpenRouterError(f"unexpected OpenRouter payload shape: {e}") from e

