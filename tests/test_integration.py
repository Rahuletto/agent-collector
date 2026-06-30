"""Integration tests for the full backend pipeline.

Tests the complete flow from borrower creation through assessment, compression, and final notice.
"""

import pytest

from backend.context.compressor import compress
from backend.context.events import write_event, read_transcript, append_turn, seed_borrower_facts
from backend.context.schema import Confidence, Stage
from backend.db.connection import get_db
from backend.agents.assessment import run_assessment_chat
from backend.agents.final_notice import run_final_notice_chat


def seed_borrower(borrower_id: str) -> None:
    """Seed a borrower for testing.

    Inserts the borrower row AND seeds known facts into the events table so
    the events-only compressor sees them. This mirrors what the workflow
    will do in production at the start of the assessment activity.
    """
    with get_db() as db:
        db.execute(
            "INSERT OR IGNORE INTO borrowers "
            "(id, name, phone, account_last4, debt_amount, debt_age_days) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (borrower_id, "Test Borrower", "+15555550100", "1234", 2500.00, 180),
        )
    seed_borrower_facts(borrower_id)


def test_assessment_agent_creates_transcript() -> None:
    """Test that assessment agent creates a transcript of at least one greeting."""
    borrower_id = "test_assessment_12345"
    seed_borrower(borrower_id)
    
    transcript = run_assessment_chat(borrower_id, max_turns=2, temperature=0.7)
    
    # Agent returns immediately after greeting, so only assistant message expected
    assert len(transcript) > 0
    assert any(msg["role"] == "assistant" for msg in transcript)


def test_assessment_agent_writes_events() -> None:
    """Test that assessment agent writes events to the database."""
    borrower_id = "test_assessment_events_12345"
    seed_borrower(borrower_id)
    
    run_assessment_chat(borrower_id, max_turns=2, temperature=0.7)
    
    # Check that transcript was written
    transcript = read_transcript(borrower_id)
    assert len(transcript) > 0


def test_compressor_with_assessment_data() -> None:
    """Test that compressor works with real assessment data."""
    borrower_id = "test_compress_assessment_12345"
    seed_borrower(borrower_id)
    
    # Run assessment to create events
    run_assessment_chat(borrower_id, max_turns=2, temperature=0.7)
    
    # Compress to HandoffPacket
    packet = compress(borrower_id)
    
    # Verify critical fields are present
    assert packet.borrower_name == "Test Borrower"  # Seeded into events from borrowers row
    assert packet.debt_amount == 2500.0
    assert packet.stage_completed == "assessment"


def test_final_notice_agent_with_packet() -> None:
    """Test that final notice agent works with HandoffPacket."""
    borrower_id = "test_final_notice_12345"
    seed_borrower(borrower_id)
    
    # Create a minimal packet
    from backend.context.schema import HandoffPacket, IncomeBand, EmotionalState, EmploymentStatus
    
    packet = HandoffPacket(
        identity_verified=True,
        borrower_name="John Doe",
        account_last4="1234",
        debt_amount=2500.0,
        debt_age_days=180,
        stage_completed=Stage.assessment,
        income_band=IncomeBand.under_1500,
        emotional_state=EmotionalState.cooperative,
        employment_status=EmploymentStatus.employed,
    )
    
    transcript, resolution_status = run_final_notice_chat(borrower_id, packet, max_turns=2, temperature=0.7)
    
    assert len(transcript) > 0
    assert resolution_status in ["RESOLVED", "NOT_RESOLVED"]


def test_full_pipeline_flow() -> None:
    """Test the full pipeline: assessment → compress → final notice."""
    borrower_id = "test_full_pipeline_12345"
    seed_borrower(borrower_id)
    
    # Step 1: Assessment
    run_assessment_chat(borrower_id, max_turns=2, temperature=0.7)
    
    # Step 2: Compress
    packet = compress(borrower_id)
    
    # Step 3: Final notice
    transcript, resolution_status = run_final_notice_chat(borrower_id, packet, max_turns=2, temperature=0.7)
    
    # Verify all steps completed
    assert len(transcript) > 0
    assert packet.borrower_name == "Test Borrower"
    assert packet.debt_amount == 2500.0


def test_assessment_with_hardship_detection() -> None:
    """Test that assessment agent detects hardship flags."""
    borrower_id = "test_hardship_12345"
    seed_borrower(borrower_id)
    
    # Manually write hardship event
    write_event(borrower_id, field="hardship_flag", value=True,
                confidence=Confidence.high, written_by="test")
    
    packet = compress(borrower_id)
    
    assert packet.hardship_flag is True


def test_assessment_with_emotional_state() -> None:
    """Test that assessment agent tracks emotional state."""
    borrower_id = "test_emotion_12345"
    seed_borrower(borrower_id)
    
    # Manually write emotional state event
    write_event(borrower_id, field="emotional_state", value="distressed",
                confidence=Confidence.high, written_by="test")
    
    packet = compress(borrower_id)
    
    assert packet.emotional_state == "distressed"


def test_assessment_with_income_band() -> None:
    """Test that assessment agent tracks income band."""
    borrower_id = "test_income_12345"
    seed_borrower(borrower_id)
    
    # Manually write income band event
    write_event(borrower_id, field="income_band", value="1500-3000",
                confidence=Confidence.high, written_by="test")
    
    packet = compress(borrower_id)
    
    assert packet.income_band == "1500-3000"


def test_assessment_with_employment_status() -> None:
    """Test that assessment agent tracks employment status."""
    borrower_id = "test_employment_12345"
    seed_borrower(borrower_id)
    
    # Manually write employment status event
    write_event(borrower_id, field="employment_status", value="self-employed",
                confidence=Confidence.high, written_by="test")
    
    packet = compress(borrower_id)
    
    assert packet.employment_status == "self-employed"


def test_assessment_with_large_debt() -> None:
    """Test that assessment agent handles large debt amounts."""
    borrower_id = "test_large_debt_12345"
    seed_borrower(borrower_id)
    
    # Manually write large debt
    write_event(borrower_id, field="debt_amount", value="50000.00",
                confidence=Confidence.high, written_by="test")
    
    packet = compress(borrower_id)
    
    assert packet.debt_amount == 50000.0


def test_assessment_with_old_debt() -> None:
    """Test that assessment agent handles old debt."""
    borrower_id = "test_old_debt_12345"
    seed_borrower(borrower_id)
    
    # Manually write old debt
    write_event(borrower_id, field="debt_age_days", value="1000",
                confidence=Confidence.high, written_by="test")
    
    packet = compress(borrower_id)
    
    assert packet.debt_age_days == 1000


def test_assessment_with_explicit_refusal() -> None:
    """Test that assessment agent tracks explicit refusal."""
    borrower_id = "test_refusal_12345"
    seed_borrower(borrower_id)
    
    # Manually write explicit refusal
    write_event(borrower_id, field="explicit_refusal", value=True,
                confidence=Confidence.high, written_by="test")
    
    packet = compress(borrower_id)
    
    assert packet.explicit_refusal is True


def test_assessment_with_identity_verified() -> None:
    """Test that assessment agent tracks identity verification."""
    borrower_id = "test_identity_12345"
    seed_borrower(borrower_id)
    
    # Manually write identity verified
    write_event(borrower_id, field="identity_verified", value=True,
                confidence=Confidence.high, written_by="test")
    
    packet = compress(borrower_id)
    
    assert packet.identity_verified is True


def test_assessment_with_confidence_tracking() -> None:
    """Test that assessment agent tracks confidence levels."""
    borrower_id = "test_confidence_12345"
    seed_borrower(borrower_id)
    
    # Write events with different confidence levels
    write_event(borrower_id, field="borrower_name", value="John Doe",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="debt_amount", value="2500.00",
                confidence=Confidence.medium, written_by="test")
    write_event(borrower_id, field="debt_age_days", value="365",
                confidence=Confidence.low, written_by="test")
    
    packet = compress(borrower_id)
    
    assert packet.confidence.get("debt_amount") == "medium"
    assert packet.confidence.get("debt_age_days") == "low"


def test_assessment_with_multiple_events_same_field() -> None:
    """Test that latest event wins for same field."""
    borrower_id = "test_multiple_12345"
    seed_borrower(borrower_id)
    
    # Write multiple events for same field
    write_event(borrower_id, field="income_band", value="<1500",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="income_band", value="1500-3000",
                confidence=Confidence.high, written_by="test")
    
    packet = compress(borrower_id)
    
    # Latest value should win
    assert packet.income_band == "1500-3000"


def test_assessment_with_unicode_characters() -> None:
    """Test that assessment agent handles unicode characters."""
    borrower_id = "test_unicode_12345"
    seed_borrower(borrower_id)
    
    # Write unicode name
    write_event(borrower_id, field="borrower_name", value="田中太郎",
                confidence=Confidence.high, written_by="test")
    
    packet = compress(borrower_id)
    
    assert packet.borrower_name == "田中太郎"


def test_assessment_with_special_characters() -> None:
    """Test that assessment agent handles special characters."""
    borrower_id = "test_special_12345"
    seed_borrower(borrower_id)
    
    # Write name with special characters
    write_event(borrower_id, field="borrower_name", value="José García",
                confidence=Confidence.high, written_by="test")
    
    packet = compress(borrower_id)
    
    assert packet.borrower_name == "José García"


def test_assessment_with_empty_transcript() -> None:
    """Test that compress returns seeded borrower facts when no agent events were written."""
    borrower_id = "test_empty_12345"
    seed_borrower(borrower_id)

    # Don't write any agent-side events; seed_borrower already wrote system facts.
    packet = compress(borrower_id)

    assert packet.identity_verified is False  # not yet verified by agent
    assert packet.borrower_name == "Test Borrower"  # seeded from borrowers row
    assert packet.debt_amount == 2500.0


def test_assessment_with_all_critical_fields() -> None:
    """Test that assessment agent handles all critical fields."""
    borrower_id = "test_all_critical_12345"
    seed_borrower(borrower_id)
    
    # Write all critical fields
    write_event(borrower_id, field="borrower_name", value="John Doe",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="account_last4", value="1234",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="debt_amount", value="2500.00",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="debt_age_days", value="365",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="identity_verified", value=True,
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="hardship_flag", value=False,
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="explicit_refusal", value=False,
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="stage_completed", value="assessment",
                confidence=Confidence.high, written_by="test")
    
    packet = compress(borrower_id)
    
    assert packet.borrower_name == "John Doe"
    assert packet.account_last4 == "1234"
    assert packet.debt_amount == 2500.0
    assert packet.debt_age_days == 365
    assert packet.identity_verified is True
    assert packet.hardship_flag is False
    assert packet.explicit_refusal is False
    assert packet.stage_completed == "assessment"


def test_assessment_with_all_droppable_fields() -> None:
    """Test that assessment agent handles all droppable fields."""
    borrower_id = "test_all_droppable_12345"
    seed_borrower(borrower_id)
    
    # Write all droppable fields
    write_event(borrower_id, field="borrower_name", value="John Doe",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="account_last4", value="1234",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="debt_amount", value="2500.00",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="debt_age_days", value="365",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="identity_verified", value=True,
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="stage_completed", value="assessment",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="income_band", value="<1500",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="employment_status", value="employed",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="emotional_state", value="cooperative",
                confidence=Confidence.high, written_by="test")
    
    packet = compress(borrower_id)
    
    assert packet.income_band == "<1500"
    assert packet.employment_status == "employed"
    assert packet.emotional_state == "cooperative"


def test_assessment_with_voice_call_fields() -> None:
    """Test that assessment agent handles voice call fields."""
    borrower_id = "test_voice_12345"
    seed_borrower(borrower_id)
    
    # Write voice call fields
    write_event(borrower_id, field="borrower_name", value="John Doe",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="account_last4", value="1234",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="debt_amount", value="2500.00",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="debt_age_days", value="365",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="identity_verified", value=True,
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="stage_completed", value="assessment",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="offer_made", value="Payment plan of $100/month",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="offer_accepted", value=True,
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="objections_raised", value="High interest rate",
                confidence=Confidence.high, written_by="test")
    
    packet = compress(borrower_id)
    
    assert packet.offer_made == "Payment plan of $100/month"
    assert packet.offer_accepted is True
    assert packet.objections_raised == ["High interest rate"]
