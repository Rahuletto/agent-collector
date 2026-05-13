"""Environment configuration. One place to read every env var we depend on.

Loaded once at import. If a required key is missing for a phase that needs it,
the corresponding helper raises a clear error rather than failing deep in a stack
trace later. Optional keys (Vapi, OpenRouter) are validated lazily by the modules
that use them, so Phase 1 work doesn't require a Vapi token.
"""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")


def _get(name: str, default: str | None = None) -> str | None:
    """Read an env var, treating empty strings as missing."""
    val = os.environ.get(name, default)
    return val if val else None


CF_ACCOUNT_ID = _get("CF_ACCOUNT_ID")
CF_API_TOKEN = _get("CF_API_TOKEN")
VAPI_API_KEY = _get("VAPI_API_KEY")
VAPI_PHONE_NUMBER_ID = _get("VAPI_PHONE_NUMBER_ID")
VAPI_WEBHOOK_SECRET = _get("VAPI_WEBHOOK_SECRET")
PUBLIC_BASE_URL = _get("PUBLIC_BASE_URL")
PHONE_NUMBER = _get("PHONE_NUMBER")
TEMPORAL_HOST = _get("TEMPORAL_HOST", "localhost:7233")
TEMPORAL_NAMESPACE = _get("TEMPORAL_NAMESPACE", "default")
TEMPORAL_TASK_QUEUE = _get("TEMPORAL_TASK_QUEUE", "collections")
DATABASE_PATH = Path(_get("DATABASE_PATH", str(PROJECT_ROOT / "data" / "collections.db")))
TRANSCRIPTS_DIR = Path(_get("TRANSCRIPTS_DIR", str(PROJECT_ROOT / "data" / "transcripts")))
LEARNING_SEED = int(_get("LEARNING_SEED", "42"))
OPENROUTER_API_KEY = _get("OPENROUTER_API_KEY")


def require_cf() -> tuple[str, str]:
    """Return (account_id, api_token) or raise. Call this from cf_client only."""
    if not CF_ACCOUNT_ID or not CF_API_TOKEN:
        raise RuntimeError(
            "CF_ACCOUNT_ID and CF_API_TOKEN are required. "
            "Copy .env.example to .env and fill them in."
        )
    return CF_ACCOUNT_ID, CF_API_TOKEN


def require_vapi() -> tuple[str, str]:
    """Return (api_key, phone_number_id) or raise. Voice path only."""
    if not VAPI_API_KEY or not VAPI_PHONE_NUMBER_ID:
        raise RuntimeError(
            "VAPI_API_KEY and VAPI_PHONE_NUMBER_ID are required for voice calls."
        )
    return VAPI_API_KEY, VAPI_PHONE_NUMBER_ID


def require_openrouter() -> str:
    """Return OpenRouter API key or raise. Simulator fallback path only."""
    if not OPENROUTER_API_KEY:
        raise RuntimeError(
            "OPENROUTER_API_KEY is required for OpenRouter fallback calls."
        )
    return OPENROUTER_API_KEY
