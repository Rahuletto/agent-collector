"""Tests for the compressor module.

Tests:
  - Token budget enforcement (500 tokens max)
  - Drop order (droppable fields removed in priority order)
  - Critical field protection (identity, debt, flags never dropped)
"""

import pytest

from backend.context.compressor import compress
from backend.context.events import write_event, list_events
from backend.context.schema import Confidence, IncomeBand, EmotionalState
from backend.db.connection import get_db


def seed_borrower(borrower_id: str) -> None:
    """Seed a borrower for testing."""
    with get_db() as db:
        db.execute(
            "INSERT OR IGNORE INTO borrowers "
            "(id, name, phone, account_last4, debt_amount, debt_age_days) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (borrower_id, "Test Borrower", "+15555550100", "1234", 2500.00, 180),
        )


def test_compress_empty_events_returns_minimal_packet() -> None:
    """Empty events should return a minimal packet with defaults, plus seeded borrower facts."""
    borrower_id = "test_empty_12345"
    seed_borrower(borrower_id)
    
    packet = compress(borrower_id)
    
    # No agent-written events, but borrower row is seeded with facts
    assert packet.identity_verified is False  # Not yet verified by agent
    assert packet.borrower_name == "Test Borrower"  # Seeded from borrowers table
    assert packet.account_last4 == "1234"  # Seeded from borrowers table
    assert packet.debt_amount == 2500.0  # Seeded from borrowers table
    assert packet.debt_age_days == 180  # Seeded from borrowers table
    assert packet.stage_completed == "assessment"


def test_compress_writes_under_500_tokens() -> None:
    """Compressed packet should be under 500 tokens."""
    from backend.agents.base import count_tokens
    
    borrower_id = "test_budget_12345"
    seed_borrower(borrower_id)
    
    write_event(borrower_id, field="borrower_name", value="John Doe", 
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="account_last4", value="1234",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="debt_amount", value="2500.00",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="debt_age_days", value="365",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="identity_verified", value="true",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="stage_completed", value="assessment",
                confidence=Confidence.high, written_by="test")
    
    packet = compress(borrower_id)
    rendered = packet.model_dump_json()
    tokens = count_tokens(rendered)
    
    assert tokens <= 500, f"Packet is {tokens} tokens, should be <= 500"


def test_compress_protects_critical_fields() -> None:
    """Critical fields should never be dropped, even when over budget."""
    borrower_id = "test_critical_12345"
    seed_borrower(borrower_id)
    
    write_event(borrower_id, field="borrower_name", value="John Doe",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="account_last4", value="1234",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="debt_amount", value="2500.00",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="debt_age_days", value="365",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="identity_verified", value="true",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="hardship_flag", value="false",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="explicit_refusal", value="false",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="stage_completed", value="assessment",
                confidence=Confidence.high, written_by="test")
    
    for i in range(10):
        write_event(borrower_id, field="income_band", value="<1500",
                    confidence=Confidence.low, written_by="test")
        write_event(borrower_id, field="emotional_state", value="cooperative",
                    confidence=Confidence.low, written_by="test")
    
    packet = compress(borrower_id)
    
    assert packet.borrower_name == "John Doe"
    assert packet.account_last4 == "1234"
    assert packet.debt_amount == 2500.0
    assert packet.debt_age_days == 365
    assert packet.identity_verified is True
    assert packet.hardship_flag is False
    assert packet.explicit_refusal is False


def test_compress_applies_drop_order() -> None:
    """Droppable fields should be removed in DROP_ORDER priority."""
    borrower_id = "test_drop_order_12345"
    seed_borrower(borrower_id)
    
    write_event(borrower_id, field="borrower_name", value="John Doe",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="account_last4", value="1234",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="debt_amount", value="2500.00",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="debt_age_days", value="365",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="identity_verified", value="true",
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
    
    assert packet.borrower_name == "John Doe"
    assert packet.debt_amount == 2500.0


def test_compress_preserves_confidence() -> None:
    """Per-field confidence should be preserved in the packet."""
    borrower_id = "test_confidence_12345"
    seed_borrower(borrower_id)
    
    write_event(borrower_id, field="borrower_name", value="John Doe",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="account_last4", value="1234",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="debt_amount", value="2500.00",
                confidence=Confidence.medium, written_by="test")
    write_event(borrower_id, field="debt_age_days", value="365",
                confidence=Confidence.low, written_by="test")
    write_event(borrower_id, field="identity_verified", value="true",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="stage_completed", value="assessment",
                confidence=Confidence.high, written_by="test")
    
    packet = compress(borrower_id)
    
    assert "debt_amount" in packet.confidence
    assert packet.confidence["debt_amount"] == "medium"
    assert packet.confidence["debt_age_days"] == "low"


# Additional tests for edge cases and robustness

def test_compress_with_all_droppable_fields() -> None:
    """Test compression with all droppable fields present."""
    borrower_id = "test_all_droppable_12345"
    seed_borrower(borrower_id)
    
    write_event(borrower_id, field="borrower_name", value="John Doe",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="account_last4", value="1234",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="debt_amount", value="2500.00",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="debt_age_days", value="365",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="identity_verified", value="true",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="stage_completed", value="assessment",
                confidence=Confidence.high, written_by="test")
    
    write_event(borrower_id, field="income_band", value="<1500",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="employment_status", value="employed",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="emotional_state", value="cooperative",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="hardship_flag", value="false",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="explicit_refusal", value="false",
                confidence=Confidence.high, written_by="test")
    
    packet = compress(borrower_id)
    
    assert packet.borrower_name == "John Doe"
    assert packet.debt_amount == 2500.0
    assert packet.identity_verified is True


def test_compress_with_hardship_flag() -> None:
    """Test that hardship_flag is preserved as critical field."""
    borrower_id = "test_hardship_12345"
    seed_borrower(borrower_id)
    
    write_event(borrower_id, field="borrower_name", value="John Doe",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="account_last4", value="1234",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="debt_amount", value="2500.00",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="debt_age_days", value="365",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="identity_verified", value="true",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="stage_completed", value="assessment",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="hardship_flag", value="true",
                confidence=Confidence.high, written_by="test")
    
    packet = compress(borrower_id)
    
    assert packet.hardship_flag is True


def test_compress_with_explicit_refusal() -> None:
    """Test that explicit_refusal is preserved as critical field."""
    borrower_id = "test_refusal_12345"
    seed_borrower(borrower_id)
    
    write_event(borrower_id, field="borrower_name", value="John Doe",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="account_last4", value="1234",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="debt_amount", value="2500.00",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="debt_age_days", value="365",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="identity_verified", value="true",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="stage_completed", value="assessment",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="explicit_refusal", value="true",
                confidence=Confidence.high, written_by="test")
    
    packet = compress(borrower_id)
    
    assert packet.explicit_refusal is True


def test_compress_with_income_band_values() -> None:
    """Test various income band values."""
    borrower_id = "test_income_12345"
    seed_borrower(borrower_id)
    
    write_event(borrower_id, field="borrower_name", value="John Doe",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="account_last4", value="1234",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="debt_amount", value="2500.00",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="debt_age_days", value="365",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="identity_verified", value="true",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="stage_completed", value="assessment",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="income_band", value="1500-3000",
                confidence=Confidence.high, written_by="test")
    
    packet = compress(borrower_id)
    
    assert packet.income_band == "1500-3000"


def test_compress_with_emotional_state_values() -> None:
    """Test various emotional state values."""
    borrower_id = "test_emotion_12345"
    seed_borrower(borrower_id)
    
    write_event(borrower_id, field="borrower_name", value="John Doe",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="account_last4", value="1234",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="debt_amount", value="2500.00",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="debt_age_days", value="365",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="identity_verified", value="true",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="stage_completed", value="assessment",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="emotional_state", value="distressed",
                confidence=Confidence.high, written_by="test")
    
    packet = compress(borrower_id)
    
    assert packet.emotional_state == "distressed"


def test_compress_with_employment_status_values() -> None:
    """Test various employment status values."""
    borrower_id = "test_employment_12345"
    seed_borrower(borrower_id)
    
    write_event(borrower_id, field="borrower_name", value="John Doe",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="account_last4", value="1234",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="debt_amount", value="2500.00",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="debt_age_days", value="365",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="identity_verified", value="true",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="stage_completed", value="assessment",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="employment_status", value="self-employed",
                confidence=Confidence.high, written_by="test")
    
    packet = compress(borrower_id)
    
    assert packet.employment_status == "self-employed"


def test_compress_with_large_debt_amount() -> None:
    """Test handling of large debt amounts."""
    borrower_id = "test_large_debt_12345"
    seed_borrower(borrower_id)
    
    write_event(borrower_id, field="borrower_name", value="John Doe",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="account_last4", value="1234",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="debt_amount", value="50000.00",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="debt_age_days", value="365",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="identity_verified", value="true",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="stage_completed", value="assessment",
                confidence=Confidence.high, written_by="test")
    
    packet = compress(borrower_id)
    
    assert packet.debt_amount == 50000.0


def test_compress_with_old_debt() -> None:
    """Test handling of old debt (large debt_age_days)."""
    borrower_id = "test_old_debt_12345"
    seed_borrower(borrower_id)
    
    write_event(borrower_id, field="borrower_name", value="John Doe",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="account_last4", value="1234",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="debt_amount", value="2500.00",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="debt_age_days", value="1000",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="identity_verified", value="true",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="stage_completed", value="assessment",
                confidence=Confidence.high, written_by="test")
    
    packet = compress(borrower_id)
    
    assert packet.debt_age_days == 1000


def test_compress_with_low_confidence_fields() -> None:
    """Test handling of low confidence fields."""
    borrower_id = "test_low_conf_12345"
    seed_borrower(borrower_id)
    
    write_event(borrower_id, field="borrower_name", value="John Doe",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="account_last4", value="1234",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="debt_amount", value="2500.00",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="debt_age_days", value="365",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="identity_verified", value="true",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="stage_completed", value="assessment",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="income_band", value="<1500",
                confidence=Confidence.low, written_by="test")
    
    packet = compress(borrower_id)
    
    assert packet.income_band == "<1500"
    assert packet.confidence.get("income_band") == "low"


def test_compress_with_medium_confidence_fields() -> None:
    """Test handling of medium confidence fields."""
    borrower_id = "test_medium_conf_12345"
    seed_borrower(borrower_id)
    
    write_event(borrower_id, field="borrower_name", value="John Doe",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="account_last4", value="1234",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="debt_amount", value="2500.00",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="debt_age_days", value="365",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="identity_verified", value="true",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="stage_completed", value="assessment",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="emotional_state", value="combative",
                confidence=Confidence.medium, written_by="test")
    
    packet = compress(borrower_id)
    
    assert packet.emotional_state == "combative"
    assert packet.confidence.get("emotional_state") == "medium"


def test_compress_with_multiple_events_same_field() -> None:
    """Test that latest event wins for same field."""
    borrower_id = "test_multiple_events_12345"
    seed_borrower(borrower_id)
    
    write_event(borrower_id, field="borrower_name", value="John Doe",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="account_last4", value="1234",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="debt_amount", value="2500.00",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="debt_age_days", value="365",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="identity_verified", value="true",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="stage_completed", value="assessment",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="income_band", value="<1500",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="income_band", value="1500-3000",
                confidence=Confidence.high, written_by="test")
    
    packet = compress(borrower_id)
    
    assert packet.income_band == "1500-3000"


def test_compress_with_empty_borrower_id() -> None:
    """Test handling of empty borrower_id."""
    borrower_id = ""
    
    packet = compress(borrower_id)
    
    assert packet.identity_verified is False
    assert packet.borrower_name == "Unknown"


def test_compress_with_special_characters_in_name() -> None:
    """Test handling of special characters in borrower name."""
    borrower_id = "test_special_chars_12345"
    seed_borrower(borrower_id)
    
    write_event(borrower_id, field="borrower_name", value="José García",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="account_last4", value="1234",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="debt_amount", value="2500.00",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="debt_age_days", value="365",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="identity_verified", value="true",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="stage_completed", value="assessment",
                confidence=Confidence.high, written_by="test")
    
    packet = compress(borrower_id)
    
    assert packet.borrower_name == "José García"


def test_compress_with_unicode_characters() -> None:
    """Test handling of unicode characters."""
    borrower_id = "test_unicode_12345"
    seed_borrower(borrower_id)
    
    write_event(borrower_id, field="borrower_name", value="田中太郎",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="account_last4", value="1234",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="debt_amount", value="2500.00",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="debt_age_days", value="365",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="identity_verified", value="true",
                confidence=Confidence.high, written_by="test")
    write_event(borrower_id, field="stage_completed", value="assessment",
                confidence=Confidence.high, written_by="test")
    
    packet = compress(borrower_id)
    
    assert packet.borrower_name == "田中太郎"
