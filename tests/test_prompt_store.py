"""Tests for backend/learning/prompt_store.py.

Tests prompt versioning operations: save, load latest, rollback, list versions.
"""

from __future__ import annotations

import pytest

from backend.db.connection import get_db
from backend.learning.prompt_store import (
    save_prompt_version,
    get_latest_prompt,
    get_prompt_version,
    rollback_to_version,
    list_versions,
    get_adopted_prompt,
)


# ---------- Setup/teardown ----------

@pytest.fixture(autouse=True)
def reset_db() -> None:
    """Reset DB before each test."""
    with get_db() as db:
        db.execute("DELETE FROM prompt_versions")
        db.commit()


# ---------- save_prompt_version ----------

def test_save_prompt_version_creates_row() -> None:
    id_ = save_prompt_version(
        agent="assessment",
        prompt_text="Test prompt v1",
    )

    with get_db() as db:
        row = db.execute(
            "SELECT * FROM prompt_versions WHERE id = ?",
            (id_,),
        ).fetchone()
        assert row is not None
        assert row["agent"] == "assessment"
        assert row["version"] == 1
        assert row["prompt_text"] == "Test prompt v1"
        assert row["adopted"] == 0


def test_save_prompt_version_monotonic_per_agent() -> None:
    save_prompt_version(agent="assessment", prompt_text="v1")
    save_prompt_version(agent="assessment", prompt_text="v2")
    save_prompt_version(agent="resolution", prompt_text="v1")

    with get_db() as db:
        rows = db.execute(
            "SELECT agent, version FROM prompt_versions ORDER BY id"
        ).fetchall()
        assert [(r["agent"], r["version"]) for r in rows] == [
            ("assessment", 1),
            ("assessment", 2),
            ("resolution", 1),
        ]


def test_save_prompt_version_with_metadata() -> None:
    id_ = save_prompt_version(
        agent="resolution",
        prompt_text="Test prompt",
        parent_version=1,
        score_mean=0.65,
        score_std=0.08,
        p_value=0.012,
        cohens_d=0.35,
        n_samples=30,
        adopted=True,
        compliance_passed=True,
        reject_reason=None,
    )

    with get_db() as db:
        row = db.execute(
            "SELECT * FROM prompt_versions WHERE id = ?",
            (id_,),
        ).fetchone()
        assert row is not None
        assert row["parent_version"] == 1
        assert row["score_mean"] == 0.65
        assert row["score_std"] == 0.08
        assert row["p_value"] == 0.012
        assert row["cohens_d"] == 0.35
        assert row["n_samples"] == 30
        assert row["adopted"] == 1
        assert row["compliance_passed"] == 1
        assert row["reject_reason"] is None


# ---------- get_latest_prompt ----------

def test_get_latest_prompt_returns_none_when_empty() -> None:
    assert get_latest_prompt("assessment") is None


def test_get_latest_prompt_returns_most_recent() -> None:
    save_prompt_version(agent="assessment", prompt_text="v1")
    save_prompt_version(agent="assessment", prompt_text="v2")
    save_prompt_version(agent="assessment", prompt_text="v3")

    latest = get_latest_prompt("assessment")
    assert latest is not None
    assert latest["version"] == 3
    assert latest["prompt_text"] == "v3"


def test_get_latest_prompt_per_agent() -> None:
    save_prompt_version(agent="assessment", prompt_text="assessment v1")
    save_prompt_version(agent="resolution", prompt_text="resolution v1")
    save_prompt_version(agent="assessment", prompt_text="assessment v2")

    assessment_latest = get_latest_prompt("assessment")
    resolution_latest = get_latest_prompt("resolution")

    assert assessment_latest is not None
    assert assessment_latest["version"] == 2
    assert assessment_latest["prompt_text"] == "assessment v2"

    assert resolution_latest is not None
    assert resolution_latest["version"] == 1
    assert resolution_latest["prompt_text"] == "resolution v1"


# ---------- get_prompt_version ----------

def test_get_prompt_version_returns_specific_version() -> None:
    save_prompt_version(agent="assessment", prompt_text="v1")
    save_prompt_version(agent="assessment", prompt_text="v2")
    save_prompt_version(agent="assessment", prompt_text="v3")

    v2 = get_prompt_version("assessment", 2)
    assert v2 is not None
    assert v2["version"] == 2
    assert v2["prompt_text"] == "v2"


def test_get_prompt_version_returns_none_when_missing() -> None:
    assert get_prompt_version("assessment", 99) is None


# ---------- list_versions ----------

def test_list_versions_returns_all_for_agent() -> None:
    save_prompt_version(agent="assessment", prompt_text="v1")
    save_prompt_version(agent="assessment", prompt_text="v2")
    save_prompt_version(agent="assessment", prompt_text="v3")

    versions = list_versions("assessment")
    assert len(versions) == 3
    assert versions[0]["version"] == 3  # newest first
    assert versions[1]["version"] == 2
    assert versions[2]["version"] == 1


def test_list_versions_empty_when_no_versions() -> None:
    assert list_versions("nonexistent") == []


# ---------- rollback_to_version ----------

def test_rollback_to_version_creates_new_version() -> None:
    save_prompt_version(agent="assessment", prompt_text="original")
    save_prompt_version(agent="assessment", prompt_text="bad_version", adopted=True)
    save_prompt_version(agent="assessment", prompt_text="also_bad")

    # Rollback to original (version 1)
    result = rollback_to_version("assessment", 1)
    assert result is True

    # Should have created a new version with parent pointing to 1
    latest = get_latest_prompt("assessment")
    assert latest is not None
    assert latest["version"] == 4
    assert latest["parent_version"] == 1
    assert latest["prompt_text"] == "original"
    assert latest["reject_reason"] == "Rolled back to version 1"
    assert latest["adopted"] == 0


def test_rollback_to_version_fails_when_version_missing() -> None:
    save_prompt_version(agent="assessment", prompt_text="v1")
    assert rollback_to_version("assessment", 99) is False


def test_rollback_to_version_fails_when_no_current() -> None:
    # No versions exist
    assert rollback_to_version("assessment", 1) is False


# ---------- get_adopted_prompt ----------

def test_get_adopted_prompt_returns_none_when_none_adopted() -> None:
    save_prompt_version(agent="assessment", prompt_text="v1", adopted=False)
    assert get_adopted_prompt("assessment") is None


def test_get_adopted_prompt_returns_adopted_version() -> None:
    save_prompt_version(agent="assessment", prompt_text="v1", adopted=False)
    save_prompt_version(agent="assessment", prompt_text="v2", adopted=True)
    save_prompt_version(agent="assessment", prompt_text="v3", adopted=False)

    adopted = get_adopted_prompt("assessment")
    assert adopted is not None
    assert adopted["version"] == 2
    assert adopted["prompt_text"] == "v2"
    assert adopted["adopted"] == 1


def test_get_adopted_prompt_returns_latest_adopted() -> None:
    save_prompt_version(agent="assessment", prompt_text="v1", adopted=True)
    save_prompt_version(agent="assessment", prompt_text="v2", adopted=False)
    save_prompt_version(agent="assessment", prompt_text="v3", adopted=True)

    adopted = get_adopted_prompt("assessment")
    assert adopted is not None
    assert adopted["version"] == 3
    assert adopted["prompt_text"] == "v3"
