"""Final Notice activity — runs the final notice agent chat loop."""

from __future__ import annotations

from temporalio import activity

from backend.agents.final_notice import run_final_notice_chat
from backend.context.compressor import compress


@activity.defn(name="run_final_notice")
async def run_final_notice(payload: dict) -> dict:
    borrower_id = payload.get("borrower_id")
    activity.logger.info(f"run_final_notice for {borrower_id}")
    
    # Compress events to HandoffPacket
    packet = compress(borrower_id)
    
    # Run the final notice chat loop
    transcript, resolution_status = run_final_notice_chat(borrower_id, packet, max_turns=3, temperature=0.7)
    
    return {
        "borrower_id": borrower_id,
        "packet": packet.model_dump(),
        "transcript": transcript,
        "resolution_status": resolution_status,
    }
