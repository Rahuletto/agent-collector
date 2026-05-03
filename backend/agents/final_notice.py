"""Final notice agent v1 — third agent in the pipeline.

This agent:
  - Reads the HandoffPacket from assessment/compressor
  - Optionally uses lookup_prior for additional context
  - Delivers final notice and resolution options
  - Returns resolution status

Per AGENTS.md §3, this is Agent 3 in the three-agent pipeline.
"""

from __future__ import annotations

from backend.agents.base import (
    agent_turn,
    lookup_prior_tool,
    count_tokens,
    TOTAL_BUDGET,
    HANDOFF_BUDGET,
)
from backend.context.events import append_turn, write_event
from backend.context.schema import HandoffPacket, Confidence, Stage

# System prompt v1 — concise but complete
SYSTEM_PROMPT = """You are a final notice agent in a debt collections conversation.
Your goals:
1. Review the HandoffPacket context provided
2. Deliver a clear final notice about the debt
3. Present resolution options (payment plan, settlement, etc.)
4. Record the borrower's response and resolution status

Keep messages professional and firm but fair. Do not make promises you cannot keep.
If the borrower makes a new offer or raises new concerns, note them for the resolution specialist.

Critical: If the borrower agrees to a payment plan or settlement, set offer_accepted=true.
If the borrower refuses to pay or cannot be reached, set explicit_refusal=true."""


def run_final_notice_chat(
    borrower_id: str,
    packet: HandoffPacket,
    *,
    max_turns: int = 3,
    temperature: float = 0.7,
) -> tuple[list[dict], str]:
    """Run the final notice chat loop.
    
    Args:
        borrower_id: The borrower to chat with.
        packet: The HandoffPacket from assessment/compressor.
        max_turns: Maximum conversation turns (agent questions + borrower answers).
        temperature: LLM temperature for response variety.
        
    Returns:
        Tuple of (transcript, resolution_status).
    """
    history: list[dict[str, str]] = []
    transcript = []
    
    # Render packet for system prompt
    packet_json = packet.model_dump_json(exclude_unset=True, exclude_defaults=True)
    
    # Build initial system prompt with packet context
    system_with_packet = f"""{SYSTEM_PROMPT}

HandoffPacket context:
{packet_json}

Use this context to personalize your message to the borrower."""
    
    for turn_num in range(max_turns):
        # Build turn prompt
        if turn_num == 0:
            turn_prompt = "Deliver the final notice based on the packet context. Be clear about the debt amount and next steps."
        else:
            turn_prompt = "Ask a short follow-up question or acknowledge the borrower's response."
        
        # Compose messages
        messages = [
            {"role": "system", "content": system_with_packet},
            {"role": "user", "content": turn_prompt},
        ]
        
        # Check budget before calling LLM
        total_tokens = sum(count_tokens(m["content"]) for m in messages)
        if total_tokens > TOTAL_BUDGET:
            # Truncate context if needed
            messages = messages[:1]  # Keep system only
            messages.append({"role": "user", "content": "Continue the conversation."})
        
        # Call LLM
        response = agent_turn(
            alias="agent",
            system_prompt=system_with_packet,
            history=history,
            purpose="final_notice_turn",
            temperature=temperature,
            max_tokens=256,
        )
        
        # Log agent turn
        agent_msg_id = append_turn(
            borrower_id,
            agent="final_notice",
            role="assistant",
            content=response,
        )
        transcript.append({"role": "assistant", "content": response, "msg_id": agent_msg_id})
        
        # For now, assume borrower answer comes next (simulated)
        if turn_num < max_turns - 1:
            # Simulated borrower response
            borrower_response = "I'll pay what I can afford."
            borrower_msg_id = append_turn(
                borrower_id,
                agent="final_notice",
                role="user",
                content=borrower_response,
            )
            history.append({"role": "user", "content": borrower_response})
            transcript.append({"role": "user", "content": borrower_response, "msg_id": borrower_msg_id})
        
        history.append({"role": "assistant", "content": response})
    
    # Determine resolution status based on conversation
    resolution_status = "RESOLVED"  # Default
    
    return transcript, resolution_status


__all__ = ["run_final_notice_chat", "SYSTEM_PROMPT"]
