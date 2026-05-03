"""Read/write the events table and the per-borrower transcript JSONL.

Per AGENTS.md §2:
  - The events table is append-only. To "update" a fact, append a new row
    with newer ts; the latest row wins at read time.
  - Each event row carries a source_msg_id pointing at a turn in the
    transcript jsonl. That's how we audit "where did this fact come from?"
  - The raw transcript on disk is the unbounded source of truth.
  - `lookup_prior` is the pull tool exposed to agents — it returns short
    excerpts from prior turns and does NOT count toward the 500-token
    handoff cap.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from backend import config
from backend.context.schema import Confidence
from backend.db.connection import get_db




def _transcript_path(borrower_id: str) -> Path:
    config.TRANSCRIPTS_DIR.mkdir(parents=True, exist_ok=True)
    return config.TRANSCRIPTS_DIR / f"{borrower_id}.jsonl"


def append_turn(
    borrower_id: str,
    *,
    agent: str,
    role: str,
    content: str,
) -> int:
    """Append one turn to the borrower's transcript. Returns the new msg_id (line index, 0-based).

    `role` is the OpenAI-style role: 'user' (borrower) or 'assistant' (agent).
    `agent` records which of the three agents owns this turn.
    """
    path = _transcript_path(borrower_id)
    existing = path.read_text().splitlines() if path.exists() else []
    msg_id = len(existing)
    line = json.dumps({
        "msg_id": msg_id,
        "agent": agent,
        "role": role,
        "content": content,
    }, ensure_ascii=False)
    with path.open("a", encoding="utf-8") as f:
        f.write(line + "\n")
    return msg_id


def read_transcript(borrower_id: str) -> list[dict]:
    """Load all turns for a borrower in order. Empty list if no transcript yet."""
    path = _transcript_path(borrower_id)
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]




def write_event(
    borrower_id: str,
    *,
    field: str,
    value: str | int | float | bool,
    confidence: Confidence | str,
    written_by: str,
    source_msg_id: int | None = None,
) -> int:
    """Append one event row. Returns the new event id."""
    conf = confidence.value if isinstance(confidence, Confidence) else str(confidence)
    if conf not in {"high", "medium", "low"}:
        raise ValueError(f"invalid confidence {conf!r}")
    val_str = _stringify(value)
    with get_db() as db:
        cur = db.execute(
            "INSERT INTO events (borrower_id, field, value, confidence, source_msg_id, written_by) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (borrower_id, field, val_str, conf, source_msg_id, written_by),
        )
        return int(cur.lastrowid or 0)


def latest_event(borrower_id: str, field: str) -> dict | None:
    """Return the most recently written event for a field, or None."""
    with get_db() as db:
        row = db.execute(
            "SELECT id, field, value, confidence, source_msg_id, written_by, ts "
            "FROM events WHERE borrower_id = ? AND field = ? "
            "ORDER BY ts DESC, id DESC LIMIT 1",
            (borrower_id, field),
        ).fetchone()
    return dict(row) if row else None


def list_events(borrower_id: str) -> list[dict]:
    """All events for a borrower, oldest first. For audit / packet assembly."""
    with get_db() as db:
        rows = db.execute(
            "SELECT id, field, value, confidence, source_msg_id, written_by, ts "
            "FROM events WHERE borrower_id = ? ORDER BY ts ASC, id ASC",
            (borrower_id,),
        ).fetchall()
    return [dict(r) for r in rows]




_WORD_RE = re.compile(r"[a-z0-9]+")


def _tokens(s: str) -> set[str]:
    return set(_WORD_RE.findall(s.lower()))


def lookup_prior(
    borrower_id: str,
    query: str,
    *,
    k: int = 2,
    max_chars_per_hit: int = 240,
) -> list[dict]:
    """Keyword search over the borrower's transcript. Returns up to k turns.

    Scoring is simple Jaccard-on-tokens — there's no embedding model here on
    purpose. Cheap, deterministic, easy to defend in interview. If a smarter
    retriever is needed later it can replace the body of this function without
    changing the call site.

    Returns a list of dicts: [{msg_id, agent, role, content_excerpt, score}, ...]
    """
    if k <= 0:
        return []
    q_tokens = _tokens(query)
    if not q_tokens:
        return []

    scored: list[tuple[float, dict]] = []
    for turn in read_transcript(borrower_id):
        t_tokens = _tokens(turn["content"])
        if not t_tokens:
            continue
        overlap = len(q_tokens & t_tokens)
        if overlap == 0:
            continue
        score = overlap / len(q_tokens | t_tokens)
        scored.append((score, turn))

    scored.sort(key=lambda x: x[0], reverse=True)
    out: list[dict] = []
    for score, turn in scored[:k]:
        excerpt = turn["content"]
        if len(excerpt) > max_chars_per_hit:
            excerpt = excerpt[: max_chars_per_hit - 1] + "…"
        out.append({
            "msg_id": turn["msg_id"],
            "agent": turn["agent"],
            "role": turn["role"],
            "content_excerpt": excerpt,
            "score": round(score, 3),
        })
    return out




def _stringify(value: str | int | float | bool) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


__all__ = [
    "append_turn",
    "read_transcript",
    "write_event",
    "latest_event",
    "list_events",
    "lookup_prior",
    "seed_borrower_facts",
]


def seed_borrower_facts(borrower_id: str) -> int:
    """Write the borrower's known-up-front facts into the events table.

    Read from the `borrowers` table and write `borrower_name`, `account_last4`,
    `debt_amount`, `debt_age_days` as high-confidence events authored by
    `system`. Idempotent-ish: it appends every time it's called (events are
    append-only) but `latest_event` will always return the most recent so
    duplicate seeding is harmless.

    This is what makes the events-only compressor work: facts the system
    knew before any conversation started are seeded once at workflow entry.
    Returns the number of event rows written.
    """
    from backend.context.schema import Confidence

    with get_db() as db:
        row = db.execute(
            "SELECT name, account_last4, debt_amount, debt_age_days FROM borrowers WHERE id = ?",
            (borrower_id,),
        ).fetchone()
    if row is None:
        raise ValueError(f"borrower {borrower_id!r} not found in borrowers table")

    facts = [
        ("borrower_name", row["name"]),
        ("account_last4", row["account_last4"]),
        ("debt_amount", float(row["debt_amount"])),
        ("debt_age_days", int(row["debt_age_days"])),
    ]
    for field, value in facts:
        write_event(
            borrower_id,
            field=field,
            value=value,
            confidence=Confidence.high,
            written_by="system",
            source_msg_id=None,
        )
    return len(facts)
