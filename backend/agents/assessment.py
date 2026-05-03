"""Assessment agent v1 — first agent in the pipeline.

This agent:
  - Greets the borrower and establishes identity
  - Collects debt details and financial picture
  - Detects hardship flags and emotional state
  - Writes events to the events table
  - Returns the full transcript for handoff

Per AGENTS.md §3, this is Agent 1 in the three-agent pipeline.
"""

from __future__ import annotations

from backend.agents.base import (
    agent_turn,
    lookup_prior_tool,
    count_tokens,
    TOTAL_BUDGET,
    HANDOFF_BUDGET,
)
from backend.context.events import append_turn, read_transcript, write_event
from backend.context.schema import Confidence, EmotionalState

# System prompt v5 — strict agent-only dialogue with context injection
SYSTEM_PROMPT_TEMPLATE = """You are a debt collection agent from Riverline Collections.

Borrower Info:
- Name: {name}
- Account ending: {account_last4}
- Debt amount: ${debt_amount:,.0f}
- Days overdue: {debt_age_days}

Goal: Verify identity → Confirm debt → Understand situation

Rules:
• Write ONLY your spoken words. No brackets, no placeholders, no narration.
• Use the actual borrower name "{name}" and account ending {account_last4}.
• Say "I'm calling from Riverline Collections" - do not use placeholders.
• Ask one question per message.
• Natural, conversational tone.
• If borrower mentions hardship, offer to discuss options.

BAD: "Hello [Name], this is [Your Name] from [Company]..."
GOOD: "Hello John Smith, I'm calling from Riverline Collections about your account ending in 5678..."

Now write ONLY your next message to the borrower. No explanations."""


def _extract_agent_dialogue(raw_response: str) -> str:
    """Strip meta-commentary and extract the first real agent sentence."""
    import re
    
    try:
        # Remove common preamble patterns
        text = re.sub(r"(?i)I'll (simulate|play|respond).*?\n", "", raw_response, count=1)
        text = re.sub(r"\*\*.*?\*\*\n?", "", text)  # Remove ** headers **
        text = re.sub(r"(?i)\(please.*?\)", "", text)  # Remove (please respond)
        text = re.sub(r"(?i)Borrower:.*?\n", "", text)  # Remove borrower lines
        text = re.sub(r"Assessment Agent:.*?\n", "", text)  # Remove "Assessment Agent:" prefix
        text = re.sub(r"(?i)\*\*.*?\*\*", "", text)  # Remove inline **headers**
        
        # Split by newlines, find first non-empty that looks like dialogue
        lines = [l.strip() for l in text.split('\n') if l.strip()]
        
        # Find first line that's actual dialogue
        for line in lines:
            if line and not line.startswith('**') and not line.startswith('*') and len(line) > 5:
                return line
        
        # If we stripped too much, return raw_response if it has content
        if raw_response.strip():
            lines_raw = [l.strip() for l in raw_response.split('\n') if l.strip() and not l.startswith('*')]
            for line in lines_raw:
                if len(line) > 10 and not any(x in line.lower() for x in ["i'll", "i will", "please respond", "borrower"]):
                    return line
                    
    except Exception as e:
        print(f"Error extracting dialogue: {e}")
    
    # Fallback
    return "Hello, I'm calling about your account. Can you confirm your name?"


def _extract_events_from_response(borrower_id: str, response: str) -> None:
    """Parse the agent's response for events to write."""
    # This is a simple implementation — in production, use LLM to extract structured data
    # For now, we'll rely on the agent to signal key facts in natural language
    
    response_lower = response.lower()
    
    # Hardship detection
    hardship_keywords = ["job loss", "unemployed", "sick", "medical", "emergency", "hardship"]
    if any(kw in response_lower for kw in hardship_keywords):
        write_event(
            borrower_id,
            field="hardship_flag",
            value=True,
            confidence=Confidence.medium,
            written_by="assessment_agent",
        )
    
    # Emotional state detection
    emotional_keywords = {
        "angry": EmotionalState.combative,
        "upset": EmotionalState.distressed,
        "anxious": EmotionalState.distressed,
        "frustrated": EmotionalState.combative,
        "confused": EmotionalState.confused,
        "cooperative": EmotionalState.cooperative,
        "helpful": EmotionalState.cooperative,
        "evasive": EmotionalState.evasive,
    }
    for kw, state in emotional_keywords.items():
        if kw in response_lower:
            write_event(
                borrower_id,
                field="emotional_state",
                value=state.value,
                confidence=Confidence.medium,
                written_by="assessment_agent",
            )
            break


def run_assessment_chat(
    borrower_id: str,
    *,
    borrower_info: dict | None = None,
    max_turns: int = 5,
    temperature: float = 0.7,
) -> list[dict]:
    """Run the assessment chat loop.
    
    Args:
        borrower_id: The borrower to chat with.
        borrower_info: Dict with name, account_last4, debt_amount, debt_age_days.
        max_turns: Maximum conversation turns (agent questions + borrower answers).
        temperature: LLM temperature for response variety.
        
    Returns:
        The full transcript of the assessment conversation.
    """
    # Build system prompt with borrower context
    info = borrower_info or {}
    system_prompt = SYSTEM_PROMPT_TEMPLATE.format(
        name=info.get("name", "the account holder"),
        account_last4=info.get("account_last4", "0000"),
        debt_amount=float(info.get("debt_amount", 0)),
        debt_age_days=int(info.get("debt_age_days", 0)),
    )
    
    history: list[dict[str, str]] = []
    transcript = []
    
    for turn_num in range(max_turns):
        # Build context with prior turns
        context_lines = []
        if turn_num > 0:
            # Show last 2 turns as context
            recent = history[-4:] if len(history) >= 4 else history
            for msg in recent:
                role = "Borrower" if msg["role"] == "user" else "Agent"
                context_lines.append(f"{role}: {msg['content']}")
        
        # Build turn prompt — MUST be directive to get only agent response
        if turn_num == 0:
            turn_prompt = "Greet the borrower and verify their name. Write only your next message as the agent."
        else:
            turn_prompt = "Reply to the borrower's last message. Write only your next agent message."
        
        # Compose messages
        messages = [
            {"role": "system", "content": system_prompt},
        ]
        if context_lines:
            messages.append({
                "role": "user",
                "content": f"Previous turns:\n" + "\n".join(context_lines),
            })
        messages.append({"role": "user", "content": turn_prompt})
        
        # Check budget before calling LLM
        total_tokens = sum(count_tokens(m["content"]) for m in messages)
        if total_tokens > TOTAL_BUDGET:
            # Truncate context if needed
            messages = messages[:2]  # Keep system + latest user
            messages.append({"role": "user", "content": "Continue the conversation."})
        
        # Call LLM
        raw_response = agent_turn(
            alias="agent",
            system_prompt=system_prompt,
            history=history,
            purpose="assessment_turn",
            temperature=temperature,
            max_tokens=256,
        )
        
        # Post-process: Extract clean agent dialogue
        # Skip meta-commentary and get to the actual speech
        response = _extract_agent_dialogue(raw_response)
        print(f"[DEBUG] Raw response length: {len(raw_response)}, extracted: {len(response)}, content: {response[:80]}")
        # Log agent turn
        agent_msg_id = append_turn(
            borrower_id,
            agent="assessment",
            role="assistant",
            content=response,
        )
        transcript.append({"role": "assistant", "content": response, "msg_id": agent_msg_id})
        
        # Extract events from response
        _extract_events_from_response(borrower_id, response)
        history.append({"role": "assistant", "content": response})
        
        # Check for borrower response (only if we expect more turns)
        # First turn is just the greeting - don't wait, return immediately
        if turn_num == 0:
            # Return after greeting so UI can show it quickly
            return transcript
        
        # For subsequent turns, wait briefly for borrower input
        if turn_num < max_turns - 1:
            from backend.context.events import read_transcript
            import time
            
            max_wait = 10  # seconds - reduced from 45
            poll_interval = 0.5
            elapsed = 0
            
            while elapsed < max_wait:
                current_transcript = read_transcript(borrower_id)
                # Find a new user message we haven't seen
                for msg in current_transcript:
                    if msg.get("role") == "user":
                        # Check if this is a new message
                        if not any(h.get("content") == msg.get("content") for h in history if h.get("role") == "user"):
                            borrower_response = msg.get("content", "")
                            if borrower_response:
                                history.append({"role": "user", "content": borrower_response})
                                transcript.append({"role": "user", "content": borrower_response})
                                break
                else:
                    time.sleep(poll_interval)
                    elapsed += poll_interval
                    continue
                break
    
    return transcript


__all__ = ["run_assessment_chat", "SYSTEM_PROMPT"]
