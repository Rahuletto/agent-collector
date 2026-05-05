"""CollectionsWorkflow — one Temporal workflow per borrower.

Linear pipeline with outcome-based exits. Temporal handles durability,
timeouts, and retries. The workflow function itself is *deterministic*:
no datetime.now(), no random, no I/O. All side effects are in activities.

Phase 1: stubs return placeholders so the orchestration is exercisable in
the Temporal UI without real agents. Phases 2 and 3 fill in real activities.
"""

from __future__ import annotations

from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy


@workflow.defn(name="CollectionsWorkflow")
class CollectionsWorkflow:
    def __init__(self) -> None:
        self.borrower_messages: list[str] = []

    @workflow.signal
    def borrower_message(self, message: str) -> None:
        """Receive borrower message ingress from API/webhook."""
        if message:
            self.borrower_messages.append(message)

    @workflow.query
    def queued_message_count(self) -> int:
        return len(self.borrower_messages)

    @workflow.run
    async def run(self, borrower_id: str) -> str:
        # --- Stage 1: Assessment chat ---
        assessment = await workflow.execute_activity(
            "run_assessment",
            borrower_id,
            schedule_to_close_timeout=timedelta(hours=24),
            retry_policy=RetryPolicy(maximum_attempts=3, backoff_coefficient=2.0),
        )

        # --- Compress to handoff packet (≤500 tok, enforced inside compressor) ---
        packet_1 = await workflow.execute_activity(
            "compress_to_packet",
            {"borrower_id": borrower_id, "transcript": assessment["transcript"], "stage": "assessment"},
            schedule_to_close_timeout=timedelta(minutes=3),
            retry_policy=RetryPolicy(maximum_attempts=2),
        )

        # --- Stage 2: Resolution voice call ---
        resolution = await workflow.execute_activity(
            "run_resolution",
            {"borrower_id": borrower_id, "packet": packet_1},
            schedule_to_close_timeout=timedelta(hours=4),
            # Voice calls don't get retried — calling someone twice is a compliance concern.
            retry_policy=RetryPolicy(maximum_attempts=1),
        )

        if resolution.get("deal_agreed"):
            return "DEAL_AGREED"

        # --- Compress again (chat + call transcript merged) ---
        packet_2 = await workflow.execute_activity(
            "compress_to_packet",
            {
                "borrower_id": borrower_id,
                "transcript": assessment["transcript"],
                "call_transcript": resolution.get("call_transcript", ""),
                "stage": "resolution",
                "prior_packet": packet_1,
            },
            schedule_to_close_timeout=timedelta(minutes=3),
            retry_policy=RetryPolicy(maximum_attempts=2),
        )

        # --- Stage 3: Final notice chat ---
        final = await workflow.execute_activity(
            "run_final_notice",
            {"borrower_id": borrower_id, "packet": packet_2},
            schedule_to_close_timeout=timedelta(hours=48),
            retry_policy=RetryPolicy(maximum_attempts=2),
        )

        if final.get("resolved"):
            return "RESOLVED"
        return "LEGAL_REFERRAL"
