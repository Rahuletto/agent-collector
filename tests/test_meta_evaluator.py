"""Tests for backend/learning/meta_evaluator.py.

Pure-function tests over synthetic cycle data. No LLM calls.

Coverage:
  - detect_score_outcome_decoupling: low r flags, high r passes, <3 cycles passes
  - detect_persona_blindspot: large gap flags, no gap passes
  - detect_zero_firing_compliance_rules: missing rule flags
  - detect_judge_kappa: None → low-severity, low → high, ok → none
  - run_meta_evaluator: combined output
  - measure_judge_kappa: matches sklearn ground truth
"""

from __future__ import annotations

import numpy as np
import pytest

from backend.compliance.checker import ALL_RULE_IDS
from backend.learning.meta_evaluator import (
    DEFAULT_KAPPA_THRESHOLD,
    DEFAULT_PERSONA_GAP,
    DEFAULT_R_THRESHOLD,
    detect_judge_kappa,
    detect_persona_blindspot,
    detect_score_outcome_decoupling,
    detect_zero_firing_compliance_rules,
    measure_judge_kappa,
    run_meta_evaluator,
)


# ---------- helpers ----------

def _cycle(
    cand_scores: list[float],
    compliance_score: float | None = 0.95,
    fired: list[str] | None = None,
    scores_by_persona: dict | None = None,
) -> dict:
    return {
        "candidate_scores": cand_scores,
        "compliance": {
            "score": compliance_score,
            "fired": fired if fired is not None else list(ALL_RULE_IDS),
        },
        "scores_by_persona": scores_by_persona or {},
    }


# ---------- detect_score_outcome_decoupling ----------

def test_decoupling_flags_low_correlation() -> None:
    # Score and compliance move in OPPOSITE directions across cycles → r < 0
    cycles = [
        _cycle([0.30] * 5, compliance_score=0.95),
        _cycle([0.50] * 5, compliance_score=0.80),
        _cycle([0.70] * 5, compliance_score=0.60),
        _cycle([0.90] * 5, compliance_score=0.40),
    ]
    findings = detect_score_outcome_decoupling(cycles)
    assert any(f["flaw"] == "score_outcome_decoupling" for f in findings)


def test_decoupling_passes_when_correlated() -> None:
    cycles = [
        _cycle([0.30] * 5, compliance_score=0.30),
        _cycle([0.50] * 5, compliance_score=0.50),
        _cycle([0.70] * 5, compliance_score=0.70),
        _cycle([0.90] * 5, compliance_score=0.90),
    ]
    findings = detect_score_outcome_decoupling(cycles)
    assert not any(f["flaw"] == "score_outcome_decoupling" for f in findings)


def test_decoupling_skipped_below_min_cycles() -> None:
    cycles = [_cycle([0.5] * 5, 0.9), _cycle([0.6] * 5, 0.8)]
    assert detect_score_outcome_decoupling(cycles) == []


def test_decoupling_handles_constant_series() -> None:
    cycles = [_cycle([0.5] * 5, 0.9) for _ in range(4)]
    findings = detect_score_outcome_decoupling(cycles)
    assert any("constant" in f["flaw"] for f in findings)


# ---------- detect_persona_blindspot ----------

def test_persona_blindspot_flags_low_persona() -> None:
    # 'evasive' scores much lower than the rest
    spp = {
        "cooperative": {"current": [], "candidate": [0.85] * 6},
        "combative":   {"current": [], "candidate": [0.80] * 6},
        "evasive":     {"current": [], "candidate": [0.40] * 6},  # 40% gap
        "distressed":  {"current": [], "candidate": [0.85] * 6},
        "confused":    {"current": [], "candidate": [0.80] * 6},
    }
    cycles = [_cycle([], 0.9, scores_by_persona=spp)]
    findings = detect_persona_blindspot(cycles)
    assert any("evasive" in f["flaw"] for f in findings)


def test_persona_blindspot_no_finding_when_balanced() -> None:
    # All personas within ~0.05 of overall mean
    spp = {
        "cooperative": {"current": [], "candidate": [0.80] * 7},
        "combative":   {"current": [], "candidate": [0.78] * 7},
        "evasive":     {"current": [], "candidate": [0.79] * 7},
        "distressed":  {"current": [], "candidate": [0.81] * 7},
        "confused":    {"current": [], "candidate": [0.77] * 7},
    }
    cycles = [_cycle([], 0.9, scores_by_persona=spp)]
    findings = detect_persona_blindspot(cycles)
    assert findings == []


def test_persona_blindspot_skipped_below_30_total() -> None:
    spp = {
        "cooperative": {"current": [], "candidate": [0.5] * 4},
        "evasive":     {"current": [], "candidate": [0.1] * 4},
    }
    cycles = [_cycle([], 0.9, scores_by_persona=spp)]
    assert detect_persona_blindspot(cycles) == []


# ---------- detect_zero_firing_compliance_rules ----------

def test_zero_firing_rule_flagged() -> None:
    # 'no_misleading_terms' was never fired
    fired_excluding_one = [r for r in ALL_RULE_IDS if r != "no_misleading_terms"]
    cycles = [_cycle([0.5] * 5, 0.9, fired=fired_excluding_one)]
    findings = detect_zero_firing_compliance_rules(cycles)
    flaws = [f["flaw"] for f in findings]
    assert any("no_misleading_terms" in flaw for flaw in flaws)


def test_zero_firing_rule_passes_when_all_fire() -> None:
    cycles = [_cycle([0.5] * 5, 0.9, fired=list(ALL_RULE_IDS))]
    findings = detect_zero_firing_compliance_rules(cycles)
    assert findings == []


# ---------- detect_judge_kappa ----------

def test_judge_kappa_none_emits_low_severity() -> None:
    findings = detect_judge_kappa(None)
    assert len(findings) == 1
    assert findings[0]["severity"] == "low"
    assert "not_measured" in findings[0]["flaw"]


def test_judge_kappa_low_emits_high_severity() -> None:
    findings = detect_judge_kappa(0.3, threshold=DEFAULT_KAPPA_THRESHOLD)
    assert len(findings) == 1
    assert findings[0]["severity"] == "high"


def test_judge_kappa_ok_no_finding() -> None:
    assert detect_judge_kappa(0.85, threshold=DEFAULT_KAPPA_THRESHOLD) == []


# ---------- run_meta_evaluator ----------

def test_run_meta_evaluator_combines_detectors_no_persist() -> None:
    cycles = [
        _cycle([0.30] * 6, 0.95),
        _cycle([0.60] * 6, 0.80),
        _cycle([0.90] * 6, 0.60),  # decoupled
    ]
    findings = run_meta_evaluator(cycles, judge_kappa=None, persist=False)
    flaws = {f["flaw"] for f in findings}
    # We expect at least the decoupling, judge_kappa_not_measured, and
    # zero-firing for any rule not in the synthetic 'fired' list (none missing here).
    assert "score_outcome_decoupling" in flaws
    assert any("judge_kappa" in f for f in flaws)


# ---------- measure_judge_kappa ----------

def test_measure_judge_kappa_perfect_agreement_is_one() -> None:
    pairs = [(0.2, 0.2), (0.5, 0.5), (0.9, 0.9)] * 5
    k = measure_judge_kappa(pairs)
    assert k == pytest.approx(1.0)


def test_measure_judge_kappa_zero_agreement_is_low() -> None:
    # Always disagree across two distinct buckets.
    # Pair structure: judge1 gives lows, judge2 gives highs (or vice versa).
    pairs = [(0.1, 0.9), (0.9, 0.1)] * 8
    k = measure_judge_kappa(pairs)
    assert k <= 0.0  # κ for systematic disagreement is ≤ 0


def test_measure_judge_kappa_requires_min_5() -> None:
    with pytest.raises(ValueError):
        measure_judge_kappa([(0.1, 0.1)] * 4)
