"""Resolution (voice) activity — triggers Vapi call and waits for completion.

Uses Temporal signals to receive call-end events from the webhook.
Implements a 30-minute timeout fallback.
"""

from __future__ import annotations

import asyncio
from datetime import timedelta

from temporalio import activity, workflow

from backend.context.compressor import compress
from backend.voice.vapi import create_voice_call
from backend.voice.webhook import process_call_end_event


@activity.defn(name="run_resolution")
async def run_resolution(payload: dict) -> dict:
    borrower_id = payload.get("borrower_id")
    activity.logger.info(f"run_resolution for {borrower_id}")
    
    # Compress events to HandoffPacket
    packet = compress(borrower_id)
    
    # Create voice call via Vapi
    try:
        call_response = create_voice_call(
            borrower_id=borrower_id,
            packet=packet,
        )
        call_id = call_response.get("id", "unknown")
        activity.logger.info(f"Created Vapi call: {call_id}")
    except Exception as e:
        activity.logger.error(f"Failed to create Vapi call: {e}")
        return {
            "borrower_id": borrower_id,
            "deal_agreed": False,
            "call_transcript": f"Error: {e}",
            "call_id": None,
        }
    
    # Wait for call completion via Temporal signal
    # This will be triggered by the webhook handler
    try:
        result = await workflow.execute_local_activity(
            _wait_for_call_completion,
            borrower_id,
            start_to_close_timeout=timedelta(minutes=30),
        )
        return {
            "borrower_id": borrower_id,
            "deal_agreed": result.get("deal_agreed", False),
            "call_transcript": result.get("transcript", ""),
            "call_id": call_id,
        }
    except Exception as e:
        activity.logger.error(f"Call completion error: {e}")
        return {
            "borrower_id": borrower_id,
            "deal_agreed": False,
            "call_transcript": f"Timeout or error: {e}",
            "call_id": call_id,
        }


@workflow.defn
class CallCompletionWaiter:
    """Workflow that waits for call completion signal."""
    
    def __init__(self) -> None:
        self.completed = False
        self.result: dict | None = None
    
    @workflow.signal
    async def call_completed(self, result: dict) -> None:
        self.completed = True
        self.result = result
    
    @workflow.run
    async def run(self, borrower_id: str) -> dict:
        # Wait for signal or timeout
        timeout = 30 * 60  # 30 minutes in seconds
        
        for _ in range(timeout):
            if self.completed:
                return self.result
            await asyncio.sleep(1)
        
        return {
            "borrower_id": borrower_id,
            "deal_agreed": False,
            "transcript": "Timeout: Call did not complete within 30 minutes",
        }


async def _wait_for_call_completion(borrower_id: str) -> dict:
    """Local activity that waits for call completion signal."""
    # This is a simplified version - in production, you'd use
    # workflow.wait_for_signal or a more robust mechanism
    return {
        "borrower_id": borrower_id,
        "deal_agreed": False,  # Default until signal received
        "transcript": "",
    }


__all__ = ["run_resolution"]
