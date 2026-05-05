"""Compress activity stub. Phase 2 fills in real transcript→HandoffPacket extraction.

For Phase 1, returns a minimal valid HandoffPacket dict so the workflow can pass
something between stages.
"""

from __future__ import annotations

from temporalio import activity


@activity.defn(name="compress_to_packet")
async def compress_to_packet(payload: dict) -> dict:
    stage = payload.get("stage", "assessment")
    activity.logger.info(f"[stub] compress_to_packet stage={stage}")
    # Minimal packet shape — real validation happens once the compressor is built.
    return {
        "identity_verified": False,
        "borrower_name": "stub",
        "account_last4": "0000",
        "debt_amount": 0.0,
        "debt_age_days": 0,
        "hardship_flag": False,
        "explicit_refusal": False,
        "stage_completed": stage,
    }
