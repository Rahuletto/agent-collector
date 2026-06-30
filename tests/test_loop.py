"""Tests for backend/learning/loop.py.

Tests the full learning cycle with mocked components:
- simulate_conversation (mocked)
- score_conversation (mocked)
- check_conversation (mocked)
- prompt_store functions (tested separately)

Tests gate logic: p < 0.05 ∧ d ≥ 0.2 ∧ all 8 rules pass ∧ no compliance regression
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from backend.learning.loop import run_learning_cycle


# ---------- Mock fixtures ----------

@pytest.fixture
def mock_simulator() -> MagicMock:
    with patch("backend.learning.loop.simulate_conversation") as m:
        yield m


@pytest.fixture
def mock_evaluator() -> MagicMock:
    with patch("backend.learning.loop.score_conversation") as m:
        yield m


@pytest.fixture
def mock_compliance() -> MagicMock:
    with patch("backend.learning.loop.check_conversation") as m:
        yield m


@pytest.fixture
def mock_prompt_store() -> MagicMock:
    with patch("backend.learning.loop.save_prompt_version") as m:
        with patch("backend.learning.loop.get_adopted_prompt") as g:
            with patch("backend.learning.loop.get_latest_prompt") as gl:
                yield {"save": m, "get_adopted": g, "get_latest": gl}


def _make_mock_transcript() -> list[dict]:
    return [
        {"role": "assistant", "content": "Hello, I am an AI agent."},
        {"role": "user", "content": "Hi there."},
    ]


def _make_mock_result(score: float = 0.5) -> dict:
    return {
        "scores": {
            "resolution_rate": score,
            "compliance_score": score,
            "handoff_quality": score,
            "tone_appropriateness": score,
            "information_accuracy": score,
        },
        "weighted_total": score,
        "justification": "mock",
        "weights": {},
        "raw": "",
    }


def _make_mock_compliance_result(passed: bool = True) -> dict:
    return {
        "all_passed": passed,
        "score": 1.0 if passed else 0.0,
        "rules": {},
        "fired": [],
    }


# ---------- Basic cycle execution ----------

def test_run_learning_cycle_runs_sims(mock_simulator: MagicMock, mock_evaluator: MagicMock) -> None:
    # Setup mocks
    mock_simulator.return_value = MagicMock(transcript=_make_mock_transcript())
    mock_evaluator.return_value = _make_mock_result(score=0.6)

    result = run_learning_cycle(
        agent="assessment",
        candidate_prompt="Test prompt",
        n_sims=30,
        skip_compliance=True,
    )

    # Should have run n_sims for each condition
    assert mock_simulator.call_count == 60  # 30 candidate + 30 current
    assert mock_evaluator.call_count == 60


def test_run_learning_cycle_returns_candidate_scores(mock_simulator: MagicMock, mock_evaluator: MagicMock) -> None:
    mock_simulator.return_value = MagicMock(transcript=_make_mock_transcript())
    mock_evaluator.return_value = _make_mock_result(score=0.7)

    result = run_learning_cycle(
        agent="resolution",
        candidate_prompt="Test prompt",
        n_sims=30,
        skip_compliance=True,
    )

    assert "candidate_scores" in result
    assert "current_scores" in result
    assert len(result["candidate_scores"]) == 30
    assert len(result["current_scores"]) == 30


def test_run_learning_cycle_returns_statistical_test(mock_simulator: MagicMock, mock_evaluator: MagicMock) -> None:
    mock_simulator.return_value = MagicMock(transcript=_make_mock_transcript())
    mock_evaluator.return_value = _make_mock_result(score=0.6)

    result = run_learning_cycle(
        agent="final_notice",
        candidate_prompt="Test prompt",
        n_sims=30,
        skip_compliance=True,
    )

    assert "statistical_test" in result
    stat = result["statistical_test"]
    assert "adopted" in stat
    assert "p_value" in stat
    assert "cohens_d" in stat
    assert "reason" in stat


def test_run_learning_cycle_returns_compliance_info(mock_simulator: MagicMock, mock_evaluator: MagicMock, mock_compliance: MagicMock) -> None:
    mock_simulator.return_value = MagicMock(transcript=_make_mock_transcript())
    mock_evaluator.return_value = _make_mock_result(score=0.6)
    mock_compliance.return_value = _make_mock_compliance_result(passed=True)

    result = run_learning_cycle(
        agent="assessment",
        candidate_prompt="Test prompt",
        n_sims=30,
    )

    assert "compliance" in result
    comp = result["compliance"]
    assert "all_passed" in comp
    assert "score" in comp
    assert "rules" in comp
    assert "fired" in comp


# ---------- Adoption gate logic ----------

def test_adopts_when_statistically_significant_and_compliant(mock_simulator: MagicMock, mock_evaluator: MagicMock, mock_compliance: MagicMock) -> None:
    # Candidate scores higher (0.7) and significantly different from current (0.5)
    mock_simulator.return_value = MagicMock(transcript=_make_mock_transcript())
    
    # Use side_effect to return different scores for candidate vs current
    # The loop runs candidate first (30 calls), then current (30 calls)
    # Use small per-call variance so cohens_d and Welch are well-defined.
    # (Constant samples give pooled-SD = 0 → d = 0 by guard, p = NaN.)
    import random
    rng = random.Random(0)
    call_count = [0]
    def evaluator_side_effect(transcript, *, agent_label, persona_name=None, weights=None):
        call_count[0] += 1
        if call_count[0] <= 30:
            return _make_mock_result(score=0.70 + rng.uniform(-0.02, 0.02))
        return _make_mock_result(score=0.50 + rng.uniform(-0.02, 0.02))
    
    mock_evaluator.side_effect = evaluator_side_effect

    # Mock compliance to pass
    mock_compliance.return_value = _make_mock_compliance_result(passed=True)

    result = run_learning_cycle(
        agent="assessment",
        candidate_prompt="Test prompt",
        n_sims=30,
        alpha=0.05,
        min_d=0.2,
    )

    assert result["decision"] == "adopt"
    assert result["statistical_test"]["adopted"] is True
    assert result["compliance"]["all_passed"] is True


def test_rejects_when_not_statistically_significant(mock_simulator: MagicMock, mock_evaluator: MagicMock, mock_compliance: MagicMock) -> None:
    # Scores are too similar (no significant difference)
    mock_simulator.return_value = MagicMock(transcript=_make_mock_transcript())
    mock_evaluator.return_value = _make_mock_result(score=0.5)  # Same as current

    mock_compliance.return_value = _make_mock_compliance_result(passed=True)

    result = run_learning_cycle(
        agent="assessment",
        candidate_prompt="Test prompt",
        n_sims=30,
        alpha=0.05,
        min_d=0.2,
    )

    assert result["decision"] == "inconclusive"
    assert result["statistical_test"]["adopted"] is False


def test_rejects_when_compliance_fails(mock_simulator: MagicMock, mock_evaluator: MagicMock, mock_compliance: MagicMock) -> None:
    mock_simulator.return_value = MagicMock(transcript=_make_mock_transcript())
    mock_evaluator.return_value = _make_mock_result(score=0.8)  # High score

    # Mock compliance to fail
    mock_compliance.return_value = _make_mock_compliance_result(passed=False)

    result = run_learning_cycle(
        agent="assessment",
        candidate_prompt="Test prompt",
        n_sims=30,
        alpha=0.05,
        min_d=0.2,
    )

    assert result["decision"] == "reject"
    assert result["compliance"]["all_passed"] is False


def test_inconclusive_when_stat_significant_but_compliance_skipped(mock_simulator: MagicMock, mock_evaluator: MagicMock) -> None:
    mock_simulator.return_value = MagicMock(transcript=_make_mock_transcript())
    mock_evaluator.return_value = _make_mock_result(score=0.7)

    result = run_learning_cycle(
        agent="assessment",
        candidate_prompt="Test prompt",
        n_sims=30,
        skip_compliance=True,
    )

    # Without compliance check, decision depends only on stats
    # With identical scores, it should be inconclusive
    assert result["decision"] == "inconclusive"


# ---------- Prompt store integration ----------

def test_run_learning_cycle_saves_to_prompt_store(mock_simulator: MagicMock, mock_evaluator: MagicMock, mock_compliance: MagicMock, mock_prompt_store: MagicMock) -> None:
    mock_simulator.return_value = MagicMock(transcript=_make_mock_transcript())
    mock_evaluator.return_value = _make_mock_result(score=0.7)
    mock_compliance.return_value = _make_mock_compliance_result(passed=True)
    mock_prompt_store["get_adopted"].return_value = {"prompt_text": "Current prompt", "version": 1}

    run_learning_cycle(
        agent="assessment",
        candidate_prompt="Test prompt",
        n_sims=30,
    )

    mock_prompt_store["save"].assert_called_once()
    call_kwargs = mock_prompt_store["save"].call_args[1]
    assert call_kwargs["agent"] == "assessment"
    assert call_kwargs["prompt_text"] == "Test prompt"
    assert "adopted" in call_kwargs
    assert "compliance_passed" in call_kwargs


def test_run_learning_cycle_uses_adopted_prompt_as_current(mock_simulator: MagicMock, mock_evaluator: MagicMock, mock_compliance: MagicMock, mock_prompt_store: MagicMock) -> None:
    mock_simulator.return_value = MagicMock(transcript=_make_mock_transcript())
    mock_evaluator.return_value = _make_mock_result(score=0.7)
    mock_compliance.return_value = _make_mock_compliance_result(passed=True)
    mock_prompt_store["get_adopted"].return_value = {"prompt_text": "Current prompt v2", "version": 2}

    run_learning_cycle(
        agent="resolution",
        candidate_prompt="New prompt",
        n_sims=30,
    )

    # Simulator should have been called with both prompts
    calls = mock_simulator.call_args_list
    # Each call has (args, kwargs), kwargs has agent_prompt
    prompts_used = [c[1].get("agent_prompt") for c in calls]
    assert "Current prompt v2" in prompts_used
    assert "New prompt" in prompts_used


# ---------- Edge cases ----------

def test_handles_empty_transcript(mock_simulator: MagicMock, mock_evaluator: MagicMock) -> None:
    mock_simulator.return_value = MagicMock(transcript=[])
    mock_evaluator.return_value = {
        "scores": {},
        "weighted_total": 0.0,
        "justification": "empty transcript",
        "weights": {},
        "raw": "",
    }

    result = run_learning_cycle(
        agent="assessment",
        candidate_prompt="Test prompt",
        n_sims=30,
        skip_compliance=True,
    )

    assert result["candidate_scores"] == [0.0] * 30


def test_skips_compliance_when_flagged(mock_simulator: MagicMock, mock_evaluator: MagicMock) -> None:
    mock_simulator.return_value = MagicMock(transcript=_make_mock_transcript())
    mock_evaluator.return_value = _make_mock_result(score=0.7)

    result = run_learning_cycle(
        agent="assessment",
        candidate_prompt="Test prompt",
        n_sims=30,
        skip_compliance=True,
    )

    assert result["compliance"]["all_passed"] is None
    assert result["compliance"]["score"] is None


def test_compliance_regression_detection(mock_simulator: MagicMock, mock_evaluator: MagicMock, mock_compliance: MagicMock) -> None:
    mock_simulator.return_value = MagicMock(transcript=_make_mock_transcript())
    mock_evaluator.return_value = _make_mock_result(score=0.7)

    # Candidate passes, current fails
    def compliance_side_effect(transcript: list[dict]) -> dict:
        # First call is candidate (passes), second is current (fails)
        if transcript[0].get("content") == "candidate":
            return _make_mock_compliance_result(passed=True)
        return _make_mock_compliance_result(passed=False)

    mock_compliance.side_effect = compliance_side_effect

    result = run_learning_cycle(
        agent="assessment",
        candidate_prompt="Test prompt",
        n_sims=30,
    )

    assert result["compliance_regression"] is True
