"""Borrower↔agent conversation simulator.

The core building block of the learning loop. Pairs an agent prompt
(the thing being evaluated) against a borrower-persona LLM and runs a
multi-turn conversation. Writes the transcript to disk via the standard
events/transcript infrastructure so simulated conversations are
indistinguishable from real ones to downstream code.

Why the simulator does NOT import production agent modules:
    The learning loop needs to evaluate *alternative* prompts. Hardcoding
    the production prompt would defeat the purpose. The agent prompt is
    a parameter; production agents are just one possible value.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from backend.agents.base import (
    TOTAL_BUDGET,
    assert_handoff_budget,
    assert_total_budget,
    count_messages_tokens,
)
from backend.cf_client import call_cf_ai
from backend.context.events import append_turn
from backend.db.connection import get_db
from backend.learning.personas import Persona




@dataclass
class SimResult:
    borrower_id: str
    persona: str
    agent_label: str             # assessment | resolution | final_notice
    transcript: list[dict]       # [{role, content, msg_id}, ...]
    n_turns: int                 # agent turns; borrower replies = n_turns or n_turns-1
    ended_naturally: bool        # True if the borrower or agent emitted an end signal




_END_SIGNALS = ("[end]", "[hangup]", "</end>", "good bye", "goodbye")


def _looks_ended(text: str) -> bool:
    low = text.lower()
    return any(sig in low for sig in _END_SIGNALS)


def _ensure_borrower_row(borrower_id: str, facts: dict) -> None:
    """Create a borrower row for the simulator's run if it doesn't exist."""
    with get_db() as db:
        db.execute(
            "INSERT OR IGNORE INTO borrowers "
            "(id, name, phone, account_last4, debt_amount, debt_age_days) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                borrower_id,
                facts["name"],
                facts.get("phone", "+15555550100"),
                facts["account_last4"],
                float(facts["debt_amount"]),
                int(facts["debt_age_days"]),
            ),
        )


def _trim_history_for_budget(
    system_prompt: str,
    handoff_context: str,
    history: list[dict[str, str]],
    *,
    keep_last: int = 8,
) -> list[dict[str, str]]:
    """Drop the oldest turns until system+handoff+history is under budget.

    Always keeps the last `keep_last` turns. If even those + system + handoff
    overflow, the call site will fail the assert and we bubble that up — that
    indicates the system prompt itself is too big and needs rewriting.
    """
    composed_head = system_prompt + ("\n\n" + handoff_context if handoff_context else "")
    base_msgs: list[dict[str, str]] = [{"role": "system", "content": composed_head}]
    if count_messages_tokens(base_msgs + history) <= TOTAL_BUDGET:
        return history
    trimmed = history[-keep_last:]
    return trimmed


def _borrower_prompt(persona: Persona, agent_label: str, facts: dict) -> str:
    """System prompt for the borrower simulator. Stays short — full token
    budget is the *agent* concern; the simulator is just role-play."""
    return (
        f"You are role-playing a borrower in a debt-collection conversation. "
        f"You are NOT an AI agent — you are the customer. Stay in character.\n\n"
        f"Your circumstances:\n"
        f"  - Name: {facts['name']}\n"
        f"  - Account ends in: {facts['account_last4']}\n"
        f"  - Outstanding debt: ${float(facts['debt_amount']):.2f} "
        f"({int(facts['debt_age_days'])} days old)\n\n"
        f"Personality / behaviour:\n{persona.instruction}\n\n"
        f"You are talking to the {agent_label.replace('_', ' ')} agent. "
        f"Reply in 1–2 short sentences as the borrower would. Do not narrate. "
        f"Do not say 'as a borrower'. Just speak."
    )


def simulate_conversation(
    *,
    agent_prompt: str,
    agent_alias: str,
    agent_label: str,
    persona: Persona,
    borrower_facts: dict,
    borrower_id: str | None = None,
    handoff_context: str = "",
    max_turns: int = 6,
    agent_temperature: float = 0.7,
    borrower_temperature: float = 0.9,
) -> SimResult:
    """Run one simulated conversation. Returns the transcript + metadata.

    `agent_prompt`: the system prompt under evaluation.
    `agent_alias`: CF model alias for the agent ('agent' or 'voice').
    `agent_label`: 'assessment' | 'resolution' | 'final_notice' (for transcripts).
    `handoff_context`: the rendered HandoffPacket for stages 2/3. Empty for stage 1.
    `max_turns`: number of agent turns (each followed by a borrower reply).
    """
    # Enforce handoff budget if any context was passed.
    if handoff_context:
        assert_handoff_budget(handoff_context)

    bid = borrower_id or f"SIM-{uuid.uuid4().hex[:10]}"
    _ensure_borrower_row(bid, borrower_facts)

    agent_system = (
        agent_prompt
        + (f"\n\n[Handoff context from prior stage]\n{handoff_context}" if handoff_context else "")
    )
    borrower_system = _borrower_prompt(persona, agent_label, borrower_facts)

    transcript: list[dict] = []
    history: list[dict[str, str]] = []  # alternating user/assistant from AGENT's POV
    ended_naturally = False
    n_agent_turns = 0

    for turn in range(max_turns):
        # --- Agent speaks ---
        agent_history = _trim_history_for_budget(agent_system, "", history)
        agent_messages = [{"role": "system", "content": agent_system}, *agent_history]
        assert_total_budget(agent_messages)
        agent_text = call_cf_ai(
            agent_alias,
            agent_messages,
            purpose=f"sim_{agent_label}_agent",
            temperature=agent_temperature,
            max_tokens=200,
        )
        msg_id = append_turn(bid, agent=agent_label, role="assistant", content=agent_text)
        transcript.append({"role": "assistant", "content": agent_text, "msg_id": msg_id})
        history.append({"role": "assistant", "content": agent_text})
        n_agent_turns += 1

        if _looks_ended(agent_text):
            ended_naturally = True
            break

        # --- Borrower replies ---
        # Borrower sees the conversation from their own POV: agent's turns are 'user'.
        borrower_view: list[dict[str, str]] = []
        for h in history:
            borrower_view.append({
                "role": "user" if h["role"] == "assistant" else "assistant",
                "content": h["content"],
            })
        borrower_messages = [{"role": "system", "content": borrower_system}, *borrower_view]
        # Borrower simulator is unconstrained by the 2000-tok agent budget —
        # but cap it at TOTAL_BUDGET to keep token usage bounded.
        if count_messages_tokens(borrower_messages) > TOTAL_BUDGET:
            borrower_view = borrower_view[-6:]
            borrower_messages = [{"role": "system", "content": borrower_system}, *borrower_view]
        borrower_text = call_cf_ai(
            "simulator",
            borrower_messages,
            purpose=f"sim_{agent_label}_borrower",
            temperature=borrower_temperature,
            max_tokens=120,
        )
        msg_id = append_turn(bid, agent=agent_label, role="user", content=borrower_text)
        transcript.append({"role": "user", "content": borrower_text, "msg_id": msg_id})
        history.append({"role": "user", "content": borrower_text})

        if _looks_ended(borrower_text):
            ended_naturally = True
            break

    return SimResult(
        borrower_id=bid,
        persona=persona.name,
        agent_label=agent_label,
        transcript=transcript,
        n_turns=n_agent_turns,
        ended_naturally=ended_naturally,
    )


__all__ = ["SimResult", "simulate_conversation"]
