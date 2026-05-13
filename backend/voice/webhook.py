"""Webhook handler for Vapi call-end events.

Receives call-end webhooks from Vapi, writes the transcript, and sends
a Temporal signal to resume the workflow.
"""

from __future__ import annotations

import hashlib
import hmac
from typing import Any

from backend import config
from backend.context.events import append_turn, write_event
from backend.context.schema import Confidence, EmotionalState
from backend.cf_client import call_cf_model


def verify_webhook_signature(
    payload: bytes,
    signature: str,
    secret: str | None = None,
) -> bool:
    """Verify Vapi webhook signature.
    
    Vapi uses HMAC-SHA256 signatures.
    """
    if not secret:
        secret = config.VAPI_WEBHOOK_SECRET
        if not secret:
            return False  # No secret to verify against
    
    expected_sig = hmac.new(
        secret.encode(),
        payload,
        hashlib.sha256,
    ).hexdigest()
    
    return hmac.compare_digest(expected_sig, signature)


def process_call_end_event(event: dict[str, Any]) -> dict:
    """Process a Vapi call-end webhook event.
    
    Args:
        event: The webhook payload from Vapi.
        
    Returns:
        Dict with borrower_id and status.
    """
    call = event.get("call", {})
    borrower_id = call.get("metadata", {}).get("borrower_id", "unknown")
    
    # Extract transcript
    transcript = call.get("transcript", [])
    
    # Write transcript to events
    for turn in transcript:
        role = turn.get("role", "assistant")
        content = turn.get("text", "")
        
        # Determine agent from turn type
        agent = "resolution" if role == "assistant" else "borrower"
        
        append_turn(
            borrower_id,
            agent=agent,
            role="assistant" if role == "assistant" else "user",
            content=content,
        )
    
    # Extract key facts from transcript
    transcript_text = " ".join(t.get("text", "") for t in transcript)
    transcript_lower = transcript_text.lower()
    
    # Hardship detection
    hardship_keywords = ["job loss", "unemployed", "sick", "medical", "emergency", "hardship"]
    if any(kw in transcript_lower for kw in hardship_keywords):
        write_event(
            borrower_id,
            field="hardship_flag",
            value=True,
            confidence=Confidence.medium,
            written_by="resolution_agent",
        )
    
    # Emotional state detection
    emotional_keywords = {
        "angry": EmotionalState.combative,
        "upset": EmotionalState.distressed,
        "anxious": EmotionalState.distressed,
        "frustrated": EmotionalState.combative,
        "cooperative": EmotionalState.cooperative,
        "helpful": EmotionalState.cooperative,
    }
    for kw, state in emotional_keywords.items():
        if kw in transcript_lower:
            write_event(
                borrower_id,
                field="emotional_state",
                value=state.value,
                confidence=Confidence.medium,
                written_by="resolution_agent",
            )
            break
    
    # Offer detection
    if "offer" in transcript_lower or "plan" in transcript_lower:
        write_event(
            borrower_id,
            field="offer_made",
            value=transcript_text[:500],
            confidence=Confidence.medium,
            written_by="resolution_agent",
        )
    
    # Resolution status
    if "yes" in transcript_lower or "agree" in transcript_lower or "pay" in transcript_lower:
        write_event(
            borrower_id,
            field="offer_accepted",
            value=True,
            confidence=Confidence.high,
            written_by="resolution_agent",
        )
    elif "no" in transcript_lower or "refuse" in transcript_lower or "won't" in transcript_lower:
        write_event(
            borrower_id,
            field="offer_accepted",
            value=False,
            confidence=Confidence.high,
            written_by="resolution_agent",
        )
    
    return {
        "borrower_id": borrower_id,
        "status": "completed",
        "transcript_length": len(transcript),
    }


def process_message_event(event: dict[str, Any]) -> dict:
    """Process a Vapi message event during an active call.
    
    Generates a borrower response using CF model to keep conversation flowing.
    """
    call_id = event.get("call", {}).get("id", "unknown")
    message = event.get("message", {})
    role = message.get("role", "assistant")
    
    if role != "assistant":
        return {"status": "ok", "action": "no_response"}
    
    assistant_text = message.get("content", "")
    call_meta = event.get("call", {})
    borrower_id = call_meta.get("metadata", {}).get("borrower_id", "unknown")
    
    transcript = call_meta.get("transcript", [])
    
    if not borrower_id or not assistant_text:
        return {"status": "ok", "action": "no_borrower_id"}
    
    messages = [
        {
            "role": "system",
            "content": "You are a borrower responding to a collections agent. Keep responses concise (1-2 sentences). Sound natural. Answer questions honestly.",
        }
    ]
    
    for turn in transcript:
        messages.append({
            "role": "assistant" if turn.get("role") == "assistant" else "user",
            "content": turn.get("text", ""),
        })
    
    messages.append({
        "role": "assistant",
        "content": assistant_text,
    })
    
    messages.append({
        "role": "user",
        "content": "Respond to what the agent just said. Keep it short.",
    })
    
    try:
        borrower_response = call_cf_model(
            messages=messages,
            max_tokens=100,
            temperature=0.6,
        )
        
        append_turn(
            borrower_id,
            agent="vapi_responder",
            role="user",
            content=borrower_response,
        )
        
        return {
            "status": "ok",
            "action": "responded",
            "response": borrower_response,
        }
    except Exception as e:
        return {
            "status": "error",
            "action": "response_failed",
            "error": str(e),
        }


__all__ = ["verify_webhook_signature", "process_call_end_event", "process_message_event"]
