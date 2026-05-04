"""Compressor — convert events table to a token-efficient HandoffPacket.

Per AGENTS.md §2:
  - The HandoffPacket is the 500-token push channel to the next agent.
  - Critical fields (identity, debt, flags) are NEVER dropped.
  - Droppable fields are removed in DROP_ORDER until under budget.
  - Confidence is tracked per-field and preserved in the packet.

This module owns the token-budget enforcement and drop policy.
"""

from __future__ import annotations

import json

from backend import config
from backend.agents.base import count_tokens, assert_handoff_budget
from backend.context.events import list_events
from backend.context.schema import (
    HandoffPacket,
    Confidence,
    IncomeBand,
    EmotionalState,
    EmploymentStatus,
    Stage,
    CRITICAL_FIELDS,
    DROP_ORDER,
)


def _parse_income_band(value: str) -> IncomeBand:
    """Parse income band string to enum."""
    mapping = {
        "<1500": IncomeBand.under_1500,
        "1500-3000": IncomeBand.band_1500_3000,
        ">3000": IncomeBand.over_3000,
        "unknown": IncomeBand.unknown,
    }
    return mapping.get(value, IncomeBand.unknown)


def _parse_emotional_state(value: str) -> EmotionalState:
    """Parse emotional state string to enum."""
    mapping = {
        "cooperative": EmotionalState.cooperative,
        "combative": EmotionalState.combative,
        "evasive": EmotionalState.evasive,
        "distressed": EmotionalState.distressed,
        "confused": EmotionalState.confused,
        "unknown": EmotionalState.unknown,
    }
    return mapping.get(value, EmotionalState.unknown)


def _parse_employment_status(value: str) -> EmploymentStatus:
    """Parse employment status string to enum."""
    mapping = {
        "employed": EmploymentStatus.employed,
        "unemployed": EmploymentStatus.unemployed,
        "self-employed": EmploymentStatus.self_employed,
        "unknown": EmploymentStatus.unknown,
    }
    return mapping.get(value, EmploymentStatus.unknown)


def _parse_bool(value: str) -> bool:
    """Parse boolean string."""
    return value.lower() == "true"


def _parse_float(value: str) -> float:
    """Parse float string."""
    return float(value)


def _parse_int(value: str) -> int:
    """Parse int string."""
    return int(value)


def _parse_list(value: str) -> list[str]:
    """Parse list string to list of strings."""
    if not value:
        return []
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return [value]


def _extract_fields(events: list[dict]) -> dict:
     """Extract latest values for each field from events list."""
     latest: dict = {}
     confidence: dict = {}
     
     for event in events:
         field = event["field"]
         value = event["value"]
         conf = event["confidence"]
         latest[field] = value
         confidence[field] = conf
     
     return latest, confidence


def _build_packet(latest: dict, confidence: dict) -> HandoffPacket:
    """Build HandoffPacket from extracted field values."""
    identity_verified = _parse_bool(latest.get("identity_verified", "false"))
    borrower_name = latest.get("borrower_name", "Unknown")
    account_last4 = latest.get("account_last4", "0000")
    debt_amount = _parse_float(latest.get("debt_amount", "0"))
    debt_age_days = _parse_int(latest.get("debt_age_days", "0"))
    hardship_flag = _parse_bool(latest.get("hardship_flag", "false"))
    explicit_refusal = _parse_bool(latest.get("explicit_refusal", "false"))
    stage_completed = Stage.assessment
    income_band = _parse_income_band(latest.get("income_band", "unknown"))
    employment_status = _parse_employment_status(latest.get("employment_status", "unknown"))
    emotional_state = _parse_emotional_state(latest.get("emotional_state", "unknown"))
    offer_made = latest.get("offer_made")
    offer_accepted = _parse_bool(latest.get("offer_accepted", "false")) if latest.get("offer_accepted") else None
    objections_raised = _parse_list(latest.get("objections_raised", "[]"))
    borrower_final_position = latest.get("borrower_final_position")
    
    return HandoffPacket(
        identity_verified=identity_verified,
        borrower_name=borrower_name,
        account_last4=account_last4,
        debt_amount=debt_amount,
        debt_age_days=debt_age_days,
        hardship_flag=hardship_flag,
        explicit_refusal=explicit_refusal,
        income_band=income_band,
        employment_status=employment_status,
        emotional_state=emotional_state,
        offer_made=offer_made,
        offer_accepted=offer_accepted,
        objections_raised=objections_raised,
        borrower_final_position=borrower_final_position,
        stage_completed=stage_completed,
        confidence=confidence,
    )


def _render_packet(packet: HandoffPacket) -> str:
    """Render HandoffPacket to JSON string."""
    return packet.model_dump_json(exclude_unset=True, exclude_defaults=True)


def _drop_fields_until_budget(rendered: str, packet: HandoffPacket) -> HandoffPacket:
    """Drop droppable fields in order until under 500-token budget."""
    current_tokens = count_tokens(rendered)
    if current_tokens <= 500:
        return packet
    
    droppable = list(DROP_ORDER)
    
    while droppable and current_tokens > 500:
        field_to_drop = droppable.pop(0)
        
        if field_to_drop == "quotes":
            if not packet.quotes:
                continue
            packet.quotes = []
        elif field_to_drop == "objections_raised":
            if not packet.objections_raised:
                continue
            packet.objections_raised = []
        elif field_to_drop == "emotional_state":
            if packet.emotional_state == EmotionalState.unknown:
                continue
            packet.emotional_state = EmotionalState.unknown
        elif field_to_drop == "employment_status":
            if packet.employment_status == EmploymentStatus.unknown:
                continue
            packet.employment_status = EmploymentStatus.unknown
        elif field_to_drop == "income_band":
            if packet.income_band == IncomeBand.unknown:
                continue
            packet.income_band = IncomeBand.unknown
        elif field_to_drop == "borrower_final_position":
            if packet.borrower_final_position is None:
                continue
            packet.borrower_final_position = None
        elif field_to_drop == "offer_accepted":
            if packet.offer_accepted is None:
                continue
            packet.offer_accepted = None
        elif field_to_drop == "offer_made":
            if packet.offer_made is None:
                continue
            packet.offer_made = None
        elif field_to_drop == "confidence":
            if not packet.confidence:
                continue
            packet.confidence = {}
        
        rendered = _render_packet(packet)
        current_tokens = count_tokens(rendered)
    
    return packet


def compress(borrower_id: str) -> HandoffPacket:
    """Compress borrower events into a token-efficient HandoffPacket.
    
    Args:
        borrower_id: The borrower whose events to compress.
        
    Returns:
        A HandoffPacket that fits within the 500-token budget.
        
    Raises:
        ValueError: If critical fields cannot satisfy the budget (should never happen).
    """
    events = list_events(borrower_id)
    
    if not events:
        return HandoffPacket(
            identity_verified=False,
            borrower_name="Unknown",
            account_last4="0000",
            debt_amount=0.0,
            debt_age_days=0,
            stage_completed=Stage.assessment,
        )
    
    latest, confidence = _extract_fields(events)
    packet = _build_packet(latest, confidence)
    rendered = _render_packet(packet)
    packet = _drop_fields_until_budget(rendered, packet)
    final_rendered = _render_packet(packet)
    assert_handoff_budget(final_rendered)
    
    return packet


__all__ = ["compress"]
