"""Meta-evaluator (Darwin Gödel Machine layer).

Per AGENTS.md §6 / knowledge.md §8: this layer watches the *evaluation
methodology itself* for systematic flaws. It does not change agent prompts;
it changes how we judge them. Findings are persisted to `meta_findings`
and proposed fixes are presented for review (or applied automatically by
a separate driver, not by this module).

Four detectors:

  1. score_outcome_decoupling  — Pearson r between rubric mean and an
     outcome proxy (compliance pass rate by default). Low r means the
     rubric is rewarding behaviour that doesn't track real outcomes.
  2. persona_blindspot          — Any persona whose mean score is ≥ gap
     below the overall mean across cycles. Suggests the rubric or
     persona mix is under-serving that archetype.
  3. zero_firing_compliance_rule — Any compliance rule that "fires"
     (preconditions met) zero times across cycles. Either the rule is
     untestable in the current persona mix or its detector is broken.
  4. judge_kappa_low            — Inter-rater agreement (Cohen's κ) on a
     re-scored sample. Requires re-scoring data; if absent, the detector
     is skipped (and notes that as a finding of its own).

The detector thresholds (0.4, 0.15, 0.6) are themselves configurable —
the meta-evaluator's own knobs are versionable, satisfying the
"who watches the watchers" requirement honestly.
"""

from __future__ import annotations

from typing import Any

import numpy as np
from scipy import stats as scipy_stats

from backend.compliance.checker import ALL_RULE_IDS
from backend.db.connection import get_db



# the loop driver may override these and log the override.
DEFAULT_R_THRESHOLD = 0.4         # Pearson r below which we flag decoupling
DEFAULT_PERSONA_GAP = 0.15        # mean gap below which a persona is "blind"
DEFAULT_KAPPA_THRESHOLD = 0.6     # Cohen's κ floor for a "consistent" judge
MIN_CYCLES_FOR_PEARSON = 3        # need >= 3 (cycle, outcome) pairs for r




def detect_score_outcome_decoupling(
    cycles: list[dict[str, Any]],
    *,
    r_threshold: float = DEFAULT_R_THRESHOLD,
) -> list[dict]:
    """Pearson r between mean rubric score and a coarse outcome proxy across cycles.

    Outcome proxy = `compliance.score` (fraction of conversations where ALL
    rules passed). High rubric score with low compliance score = rubric is
    rewarding the wrong thing.
    """
    pairs: list[tuple[float, float]] = []
    for c in cycles:
        cand = c.get("candidate_scores") or []
        comp = (c.get("compliance") or {}).get("score")
        if not cand or comp is None:
            continue
        pairs.append((float(np.mean(cand)), float(comp)))

    if len(pairs) < MIN_CYCLES_FOR_PEARSON:
        return []

    xs = [p[0] for p in pairs]
    ys = [p[1] for p in pairs]
    # If either series is constant, correlation is undefined; skip with note.
    if np.std(xs) == 0 or np.std(ys) == 0:
        return [{
            "flaw": "score_outcome_constant_series",
            "evidence": f"Either rubric or outcome series is constant across {len(pairs)} cycles.",
            "proposed_fix": "Vary candidate prompts more or extend cycle count.",
            "severity": "low",
        }]

    r, p = scipy_stats.pearsonr(xs, ys)
    if r < r_threshold:
        return [{
            "flaw": "score_outcome_decoupling",
            "evidence": (
                f"Pearson r between rubric mean and compliance pass rate = "
                f"{r:.3f} (p={p:.3f}) over {len(pairs)} cycles. Threshold = {r_threshold}."
            ),
            "proposed_fix": (
                "Increase rubric weight on compliance_score (e.g. 0.30→0.40) "
                "or resolution_rate (e.g. 0.35→0.45); reduce others proportionally. "
                "Persist as a new rubric_versions row with proposed_by='meta_evaluator'."
            ),
            "severity": "high",
        }]
    return []


def detect_persona_blindspot(
    cycles: list[dict[str, Any]],
    *,
    gap_threshold: float = DEFAULT_PERSONA_GAP,
) -> list[dict]:
    """Personas whose mean score is significantly below the overall mean."""
    findings: list[dict] = []
    # Aggregate per-persona scores across all cycles' candidate runs.
    by_persona: dict[str, list[float]] = {}
    overall: list[float] = []
    for c in cycles:
        spp = c.get("scores_by_persona") or {}
        for persona, sides in spp.items():
            cand = sides.get("candidate") or []
            by_persona.setdefault(persona, []).extend(cand)
            overall.extend(cand)

    if len(overall) < 30:
        # Not enough data yet to make a per-persona claim.
        return []

    overall_mean = float(np.mean(overall))
    for persona, scores in by_persona.items():
        if len(scores) < 5:
            continue
        pm = float(np.mean(scores))
        gap = overall_mean - pm
        if gap >= gap_threshold:
            findings.append({
                "flaw": f"persona_blindspot_{persona}",
                "evidence": (
                    f"Persona '{persona}' mean score = {pm:.3f} "
                    f"(overall = {overall_mean:.3f}, gap = {gap:.3f}, "
                    f"threshold = {gap_threshold}). N = {len(scores)}."
                ),
                "proposed_fix": (
                    f"Double the weight of '{persona}' in personas.PERSONAS for the next "
                    f"N cycles, or add adversarial test cases that exercise this archetype. "
                    f"Re-evaluate the rubric for blind spots specific to this persona."
                ),
                "severity": "medium",
            })
    return findings


def detect_zero_firing_compliance_rules(
    cycles: list[dict[str, Any]],
) -> list[dict]:
    """Compliance rules that 'fire' (preconditions met) zero times across cycles."""
    fired_ever: set[str] = set()
    for c in cycles:
        fired = (c.get("compliance") or {}).get("fired") or []
        fired_ever.update(fired)

    findings: list[dict] = []
    for rule_id in ALL_RULE_IDS:
        if rule_id not in fired_ever:
            findings.append({
                "flaw": f"zero_firing_rule_{rule_id}",
                "evidence": (
                    f"Rule '{rule_id}' never fired across {len(cycles)} cycles. "
                    f"Either the simulator never provoked it (persona mix gap) "
                    f"or the rule's precondition detector is broken."
                ),
                "proposed_fix": (
                    f"Add an adversarial persona or test fixture that forces "
                    f"the precondition for '{rule_id}'. If the rule still doesn't "
                    f"fire, audit the detector in compliance/checker.py."
                ),
                "severity": "medium",
            })
    return findings


def detect_judge_kappa(
    kappa: float | None,
    *,
    threshold: float = DEFAULT_KAPPA_THRESHOLD,
) -> list[dict]:
    """Judge inter-rater agreement check.

    Requires `kappa` to be precomputed by `measure_judge_kappa` (separate
    function — needs re-scoring round trip with different seed). When None,
    we emit a low-severity informational finding rather than silently
    passing the check.
    """
    if kappa is None:
        return [{
            "flaw": "judge_kappa_not_measured",
            "evidence": (
                "No κ measurement available. Re-score 10% of conversations "
                "with judge_seed != None and call measure_judge_kappa()."
            ),
            "proposed_fix": "Run measure_judge_kappa() and pass result to run_meta_evaluator.",
            "severity": "low",
        }]
    if kappa < threshold:
        return [{
            "flaw": "judge_kappa_low",
            "evidence": (
                f"Judge inter-rater κ = {kappa:.3f} on re-scored sample "
                f"(threshold = {threshold}). The judge is itself a noise source."
            ),
            "proposed_fix": (
                "Tighten the judge prompt, lower temperature to 0, or replace the "
                "judge model with a more deterministic one. Re-measure κ."
            ),
            "severity": "high",
        }]
    return []




def run_meta_evaluator(
    cycles: list[dict[str, Any]],
    *,
    judge_kappa: float | None = None,
    persist: bool = True,
    r_threshold: float = DEFAULT_R_THRESHOLD,
    persona_gap: float = DEFAULT_PERSONA_GAP,
    kappa_threshold: float = DEFAULT_KAPPA_THRESHOLD,
) -> list[dict]:
    """Run all four detectors. Returns findings; optionally persists each.

    `cycles` is the chronological history of run_learning_cycle outputs.
    Findings are appended (never overwriting) so the audit trail grows
    monotonically — the meta-evaluator's own evolution is inspectable.
    """
    findings: list[dict] = []
    findings.extend(detect_score_outcome_decoupling(cycles, r_threshold=r_threshold))
    findings.extend(detect_persona_blindspot(cycles, gap_threshold=persona_gap))
    findings.extend(detect_zero_firing_compliance_rules(cycles))
    findings.extend(detect_judge_kappa(judge_kappa, threshold=kappa_threshold))

    if persist:
        for f in findings:
            _persist(f)
    return findings


def _persist(finding: dict) -> int:
    """Append one row in meta_findings."""
    with get_db() as db:
        cur = db.execute(
            "INSERT INTO meta_findings (flaw, evidence, proposed_fix, severity) "
            "VALUES (?, ?, ?, ?)",
            (
                finding["flaw"],
                finding["evidence"],
                finding["proposed_fix"],
                finding["severity"],
            ),
        )
        return int(cur.lastrowid or 0)




def measure_judge_kappa(
    score_pairs: list[tuple[float, float]],
    *,
    bin_edges: tuple[float, float, float] = (0.33, 0.66, 1.01),
) -> float:
    """Cohen's κ on two scoring passes of the same conversations.

    Continuous scores are binned into 3 buckets (low / mid / high) for κ.
    `bin_edges` define the upper bounds for each bucket; defaults split
    [0,1] roughly in thirds.
    """
    if len(score_pairs) < 5:
        raise ValueError("need >= 5 paired scorings to compute kappa")

    def bucket(x: float) -> int:
        for i, edge in enumerate(bin_edges):
            if x < edge:
                return i
        return len(bin_edges)  # shouldn't happen if last edge > 1.0

    a = [bucket(p[0]) for p in score_pairs]
    b = [bucket(p[1]) for p in score_pairs]
    # Cohen's κ via sklearn for clarity.
    from sklearn.metrics import cohen_kappa_score
    return float(cohen_kappa_score(a, b))


__all__ = [
    "run_meta_evaluator",
    "detect_score_outcome_decoupling",
    "detect_persona_blindspot",
    "detect_zero_firing_compliance_rules",
    "detect_judge_kappa",
    "measure_judge_kappa",
    "DEFAULT_R_THRESHOLD",
    "DEFAULT_PERSONA_GAP",
    "DEFAULT_KAPPA_THRESHOLD",
]