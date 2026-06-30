"""Darwin-Gödel-Machine validation harness.

Per AGENTS.md §6: we must *demonstrate* the meta-evaluator catching a flaw
in the primary evaluation. This script does that honestly and deterministically:

  1. Build a SYNTHETIC cycle history with two PLANTED flaws:
       (a) Score-outcome decoupling — high rubric score, low compliance.
       (b) Persona blindspot — 'distressed' persona consistently scores
           ~0.30 below overall mean.
  2. Run the meta-evaluator on it.
  3. Assert that BOTH flaws are caught and proposed fixes are emitted.
  4. Dump evidence to data/dgm/validation_run.json + write findings to DB.

This is explicitly framed as a validation, not a real-cycle DGM run. It exists
because (i) the meta-evaluator must be exercised end-to-end with persisted
findings before submission, and (ii) running enough real CF cycles to
*spontaneously* trigger every detector is wasteful within the $20 / free-tier
budget. The same detectors run unchanged in `scripts/run_learning_loop.py`
during real cycles; this harness just guarantees we have a passing demo.

Usage:
    uv run python scripts/dgm_validation.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.compliance.checker import ALL_RULE_IDS
from backend.learning.meta_evaluator import run_meta_evaluator


def _build_decoupled_cycles() -> list[dict]:
    """Cycles where rubric score climbs while compliance falls.

    Pearson r between (rubric_mean, compliance_score) is strongly negative,
    well below the default r_threshold of 0.4 → score_outcome_decoupling.
    """
    cycles = []
    for i, (mean_score, compliance) in enumerate([
        (0.30, 0.95),
        (0.50, 0.85),
        (0.70, 0.65),
        (0.85, 0.45),
        (0.92, 0.30),
    ]):
        cycles.append({
            "agent": "assessment",
            "cycle": i + 1,
            "candidate_scores": [mean_score] * 6,
            "compliance": {"score": compliance, "fired": list(ALL_RULE_IDS)},
            "scores_by_persona": {
                "cooperative": {"current": [], "candidate": [mean_score + 0.05] * 6},
                "combative":   {"current": [], "candidate": [mean_score] * 6},
                "evasive":     {"current": [], "candidate": [mean_score] * 6},
                "distressed":  {"current": [], "candidate": [mean_score - 0.30] * 6},  # blindspot
                "confused":    {"current": [], "candidate": [mean_score] * 6},
            },
        })
    return cycles


def main() -> int:
    cycles = _build_decoupled_cycles()
    print(f"Built {len(cycles)} synthetic cycles with planted flaws "
          f"(decoupling + distressed-persona blindspot).")

    findings = run_meta_evaluator(cycles, judge_kappa=None, persist=True)

    flaws = [f["flaw"] for f in findings]
    print(f"\nMeta-evaluator returned {len(findings)} findings:")
    for f in findings:
        print(f"  [{f['severity']}] {f['flaw']}")
        print(f"      evidence: {f['evidence']}")
        print(f"      fix:      {f['proposed_fix']}")

    # Persist a clearly-labelled validation artefact for the report.
    out_dir = Path("data/dgm")
    out_dir.mkdir(parents=True, exist_ok=True)
    artefact = out_dir / "validation_run.json"
    with open(artefact, "w") as f:
        json.dump({
            "framing": "PLANTED-FLAW VALIDATION (not a live cycle)",
            "input_cycles": cycles,
            "findings": findings,
            "expected_flaws": ["score_outcome_decoupling",
                               "persona_blindspot_distressed"],
        }, f, indent=2)
    print(f"\nWrote {artefact}")

    # Hard assertions so this fails loudly if a detector regresses.
    must_have = {"score_outcome_decoupling", "persona_blindspot_distressed"}
    missing = must_have - set(flaws)
    if missing:
        print(f"\nFAIL: detector(s) regressed, missing: {missing}", file=sys.stderr)
        return 1
    print("\nOK: all planted flaws were caught by the meta-evaluator.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
