"""Vapi integration — create voice calls with CF as the LLM backend.

Vapi's custom-llm provider expects an OpenAI-compatible endpoint.
We point it at our Cloudflare Workers AI endpoint.
"""

from __future__ import annotations

import os
from typing import Any

import httpx

from backend import config
from backend.context.schema import HandoffPacket

VAPI_BASE_URL = "https://api.vapi.ai"


def create_voice_call(
    *,
    borrower_id: str,
    packet: HandoffPacket,
    phone_number_id: str | None = None,
) -> dict:
    """Create a voice call via Vapi API.
    
    Args:
        borrower_id: The borrower to call.
        packet: The HandoffPacket with system prompt context.
        phone_number_id: Optional Vapi phone number ID. Uses config if not provided.
        
    Returns:
        The Vapi call response with call ID.
        
    Raises:
        RuntimeError: If VAPI_API_KEY or VAPI_PHONE_NUMBER_ID not set.
    """
    api_key = config.VAPI_API_KEY
    if not api_key:
        raise RuntimeError("VAPI_API_KEY is required for voice calls")
    
    phone_id = phone_number_id or config.VAPI_PHONE_NUMBER_ID
    if not phone_id:
        raise RuntimeError("VAPI_PHONE_NUMBER_ID is required for voice calls")
    
    # Render packet for system prompt
    packet_json = packet.model_dump_json(exclude_unset=True, exclude_defaults=True)
    
    # System prompt with packet context
    system_prompt = f"""You are a collections agent speaking to a borrower.
Your goals:
1. Verify identity
2. Confirm debt amount and age
3. Identify hardship flags
4. Note emotional state
5. Present resolution options

Context from assessment stage:
{packet_json}

Speak naturally and professionally. Keep responses concise for voice.
If the borrower asks about payment plans, say you'll connect them with a resolution specialist."""

    # Vapi call payload
    payload: dict[str, Any] = {
        "phoneNumberId": phone_id,
        "name": f"Collection Call - {borrower_id}",
        "firstMessage": "Hello, this is a collection call regarding an outstanding debt.",
        "model": {
            "provider": "custom-llm",
            "model": "llama-3.1-8b",
            "messages": [
                {"role": "system", "content": system_prompt},
            ],
            "temperature": 0.7,
            "maxTokens": 256,
        },
        "voice": "alloy",
        "language": "en",
    }
    
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    
    url = f"{VAPI_BASE_URL}/call"
    
    try:
        resp = httpx.post(url, headers=headers, json=payload, timeout=30.0)
    except httpx.HTTPError as e:
        raise RuntimeError(f"Vapi API error: {e}")
    
    if resp.status_code >= 400:
        raise RuntimeError(f"Vapi API returned {resp.status_code}: {resp.text[:500]}")
    
    return resp.json()


def create_custom_llm_config() -> dict:
    """Create a custom-llm config pointing to our CF Workers AI endpoint.
    
    This is used when Vapi needs to know where to send LLM requests.
    """
    account_id, api_token = config.require_cf()
    
    return {
        "provider": "custom-llm",
        "baseUrl": f"https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/v1",
        "headers": {
            "Authorization": f"Bearer {api_token}",
            "Content-Type": "application/json",
        },
        "model": "@cf/meta/llama-3.1-8b-instruct",
    }


__all__ = ["create_voice_call", "create_custom_llm_config"]
