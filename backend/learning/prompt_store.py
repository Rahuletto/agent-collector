"""Prompt versioning store. Save, load latest, rollback, list versions.

Writes to prompt_versions table in DB. Each prompt update creates a new version
with the statistical evidence that led to the decision.
"""

from __future__ import annotations

from typing import Any

from backend.db.connection import get_db


def save_prompt_version(
    agent: str,
    prompt_text: str,
    parent_version: int | None = None,
    score_mean: float | None = None,
    score_std: float | None = None,
    p_value: float | None = None,
    cohens_d: float | None = None,
    n_samples: int | None = None,
    adopted: bool = False,
    compliance_passed: bool = False,
    reject_reason: str | None = None,
) -> int:
    """Save a prompt version to the DB. Returns the new row id."""
    with get_db() as db:
        # Get next version number for this agent
        row = db.execute(
            "SELECT COALESCE(MAX(version), 0) + 1 AS next_version FROM prompt_versions WHERE agent = ?",
            (agent,),
        ).fetchone()
        next_version = row["next_version"] if row else 1

        db.execute(
            """INSERT INTO prompt_versions (
                agent, version, prompt_text, parent_version,
                score_mean, score_std, p_value, cohens_d, n_samples,
                adopted, compliance_passed, reject_reason
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                agent,
                next_version,
                prompt_text,
                parent_version,
                score_mean,
                score_std,
                p_value,
                cohens_d,
                n_samples,
                1 if adopted else 0,
                1 if compliance_passed else 0,
                reject_reason,
            ),
        )
        db.commit()
        # Return the AUTOINCREMENT id, not the version number
        return db.execute("SELECT last_insert_rowid()").fetchone()[0]


def get_latest_prompt(agent: str) -> dict | None:
    """Get the latest prompt version for an agent. Returns None if no versions."""
    with get_db() as db:
        row = db.execute(
            """SELECT id, agent, version, prompt_text, parent_version,
                score_mean, score_std, p_value, cohens_d, n_samples,
                adopted, compliance_passed, reject_reason,
                datetime(created_at) as created_at
             FROM prompt_versions
             WHERE agent = ?
             ORDER BY version DESC
             LIMIT 1""",
            (agent,),
        ).fetchone()
        if row is None:
            return None
        return dict(row)


def get_prompt_version(agent: str, version: int) -> dict | None:
    """Get a specific prompt version by version number."""
    with get_db() as db:
        row = db.execute(
            """SELECT id, agent, version, prompt_text, parent_version,
                score_mean, score_std, p_value, cohens_d, n_samples,
                adopted, compliance_passed, reject_reason,
                datetime(created_at) as created_at
             FROM prompt_versions
             WHERE agent = ? AND version = ?""",
            (agent, version),
        ).fetchone()
        if row is None:
            return None
        return dict(row)


def rollback_to_version(agent: str, version: int) -> bool:
    """Rollback to a specific version. Returns True if successful.
    
    Creates a new version that copies the prompt from the specified version,
    marking it as a rollback.
    """
    with get_db() as db:
        # Verify version exists
        row = db.execute(
            "SELECT id, prompt_text FROM prompt_versions WHERE agent = ? AND version = ?",
            (agent, version),
        ).fetchone()
        if row is None:
            return False

        # Create new version that copies the rolled-back prompt
        # with a note that this is a rollback
        save_prompt_version(
            agent=agent,
            prompt_text=row["prompt_text"],
            parent_version=version,
            adopted=False,
            compliance_passed=False,
            reject_reason=f"Rolled back to version {version}",
        )
        return True


def list_versions(agent: str) -> list[dict]:
    """List all versions for an agent, newest first."""
    with get_db() as db:
        rows = db.execute(
            """SELECT id, agent, version, prompt_text, parent_version,
                score_mean, score_std, p_value, cohens_d, n_samples,
                adopted, compliance_passed, reject_reason,
                datetime(created_at) as created_at
             FROM prompt_versions
             WHERE agent = ?
             ORDER BY version DESC""",
            (agent,),
        ).fetchall()
        return [dict(row) for row in rows]


def get_adopted_prompt(agent: str) -> dict | None:
    """Get the currently adopted prompt for an agent."""
    with get_db() as db:
        row = db.execute(
            """SELECT id, agent, version, prompt_text, parent_version,
                score_mean, score_std, p_value, cohens_d, n_samples,
                adopted, compliance_passed, reject_reason,
                datetime(created_at) as created_at
             FROM prompt_versions
             WHERE agent = ? AND adopted = 1
             ORDER BY version DESC
             LIMIT 1""",
            (agent,),
        ).fetchone()
        if row is None:
            return None
        return dict(row)


__all__ = [
    "save_prompt_version",
    "get_latest_prompt",
    "get_prompt_version",
    "rollback_to_version",
    "list_versions",
    "get_adopted_prompt",
]
