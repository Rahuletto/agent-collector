"""Shared agent plumbing: token counting, budget enforcement, and the
`lookup_prior` tool the chat loop exposes to the agent.

Why tiktoken cl100k_base for everything (even llama models):
    Llama uses its own sentencepiece tokenizer; tiktoken cl100k is not the
    "true" tokenizer, but it overestimates llama tokens by ~10%. For a
    *budget* check that's conservatively safe — we'd rather reject a prompt
    that would have just barely fit than ship one that quietly overflows.
    Bundling the real llama tokenizer is a 500MB+ dependency we don't need.
"""

from __future__ import annotations

import json
from typing import Any

import tiktoken

from backend.cf_client import call_cf_ai
from backend.context.events import lookup_prior

_ENC = tiktoken.get_encoding("cl100k_base")




def count_tokens(text: str) -> int:
    """Estimate token count. Conservative (overcounts for llama)."""
    return len(_ENC.encode(text))


def count_messages_tokens(messages: list[dict[str, str]]) -> int:
    """Sum of token counts across a chat-completions message list.
    Includes a small per-message overhead matching OpenAI's accounting."""
    total = 0
    for m in messages:
        # 4-token per-message overhead (role + separators), rough but standard.
        total += 4 + count_tokens(m.get("content", ""))
    return total


# Per AGENTS.md §0 non-negotiables.
TOTAL_BUDGET = 2000
HANDOFF_BUDGET = 500


def assert_total_budget(messages: list[dict[str, str]]) -> int:
    """Raise ValueError if the agent's combined system+context exceeds 2000 tokens.
    Returns the actual count for logging."""
    n = count_messages_tokens(messages)
    if n > TOTAL_BUDGET:
        raise ValueError(
            f"agent context budget exceeded: {n} tokens > {TOTAL_BUDGET}. "
            f"Trim system prompt or shrink handoff packet."
        )
    return n


def assert_handoff_budget(rendered: str) -> int:
    """Raise ValueError if the rendered handoff context exceeds 500 tokens.
    The compressor's drop policy must run before this is asserted in production."""
    n = count_tokens(rendered)
    if n > HANDOFF_BUDGET:
        raise ValueError(
            f"handoff context budget exceeded: {n} tokens > {HANDOFF_BUDGET}. "
            f"Compressor drop policy did not run or did not run completely."
        )
    return n




def lookup_prior_tool(borrower_id: str, query: str, k: int = 2) -> str:
    """Return up to k transcript snippets matching the query, formatted for
    injection into the next agent turn. Empty string if nothing matched.

    This is the documented PULL channel for retrieving prior context that
    didn't make it into the 500-token push packet. Per AGENTS.md §2 the
    interpretation we ship is: pull does not count toward the 500-token cap
    because it is dynamic, not part of the static handoff context.
    """
    hits = lookup_prior(borrower_id, query, k=k)
    if not hits:
        return ""
    lines = []
    for h in hits:
        who = "borrower" if h["role"] == "user" else "agent"
        lines.append(f"[turn #{h['msg_id']} {who}] {h['content_excerpt']}")
    return "\n".join(lines)




def agent_turn(
    *,
    alias: str,
    system_prompt: str,
    history: list[dict[str, str]],
    purpose: str,
    temperature: float = 0.7,
    max_tokens: int = 256,
) -> str:
    """Run one agent turn: prepend system prompt to history, assert budget, call CF.

    `history` is the conversation so far in OpenAI shape (role/content). The
    system message is supplied separately; this function composes them.
    Returns the assistant text. Raises ValueError if budget exceeded — the
    caller decides how to recover (truncate, shrink prompt, fail loudly).
    """
    messages: list[dict[str, str]] = [{"role": "system", "content": system_prompt}]
    messages.extend(history)
    assert_total_budget(messages)
    return call_cf_ai(
        alias,
        messages,
        purpose=purpose,
        temperature=temperature,
        max_tokens=max_tokens,
    )




def parse_json_object(text: str) -> dict[str, Any]:
    """Best-effort JSON parse from an LLM response.
    Strips ```json fences and leading prose. Raises ValueError on failure.
    Used by the compressor and the borrower simulator's structured outputs.
    """
    if not isinstance(text, str):
        text = str(text)
    s = text.strip()
    if s.startswith("```"):
        # remove ```json or ``` opening, and trailing ```
        s = s.split("```", 2)
        s = s[1] if len(s) >= 2 else text
        if s.lower().startswith("json"):
            s = s[4:]
        s = s.rsplit("```", 1)[0]
    # find the first { and last }
    start = s.find("{")
    end = s.rfind("}")
    if start == -1 or end == -1:
        raise ValueError(f"no JSON object found in LLM response: {text[:200]!r}")
    return json.loads(s[start : end + 1])


__all__ = [
    "count_tokens",
    "count_messages_tokens",
    "TOTAL_BUDGET",
    "HANDOFF_BUDGET",
    "assert_total_budget",
    "assert_handoff_budget",
    "lookup_prior_tool",
    "agent_turn",
    "parse_json_object",
]
