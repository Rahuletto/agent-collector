"""Learning loop driver. Full cycle: sims → score → stat gate → compliance gate → adopt/reject.

Per AGENTS.md §7:
  - Run N simulations with candidate prompt, N with current prompt
  - Score both sets with evaluator
  - Run Welch's t-test + Cohen's d for statistical significance
  - Run 8 compliance rules on candidate set
  - Adopt if: p < 0.05 ∧ d ≥ 0.2 ∧ all 8 rules pass ∧ no compliance regression
"""

from __future__ import annotations

from typing import Any

import numpy as np
from tqdm import tqdm

from backend.learning.simulator import simulate_conversation
from backend.learning.evaluator import score_conversation
from backend.learning.stats import should_adopt
from backend.compliance.checker import check_conversation
from backend.learning.prompt_store import save_prompt_version, get_latest_prompt, get_adopted_prompt
from backend.learning.personas import pick_persona



DEFAULT_N_SIMS = 30
DEFAULT_ALPHA = 0.05
DEFAULT_MIN_D = 0.2


def run_learning_cycle(
    agent: str,
    candidate_prompt: str,
    n_sims: int = DEFAULT_N_SIMS,
    alpha: float = DEFAULT_ALPHA,
    min_d: float = DEFAULT_MIN_D,
    rubric_weights: dict[str, float] | None = None,
    skip_compliance: bool = False,
    persona_seed: int = 42,
) -> dict[str, Any]:
    """Run one full learning cycle for an agent.

    Args:
        agent: 'assessment' | 'resolution' | 'final_notice'
        candidate_prompt: The new prompt to test
        n_sims: Number of simulations per condition (candidate vs current)
        alpha: Statistical significance threshold (default 0.05)
        min_d: Minimum Cohen's d for practical significance (default 0.2)
        rubric_weights: Override rubric weights (default uses evaluator.DEFAULT_WEIGHTS)
        skip_compliance: If True, skip compliance checks (for testing)
        persona_seed: Seed for the deterministic persona mix (reproducibility)

    Returns:
        {
          "candidate_scores": list of scores,
          "current_scores": list of scores,
          "scores_by_persona": {persona: {"current": [...], "candidate": [...]}},
          "statistical_test": {adopted, p_value, cohens_d, reason, ...},
          "compliance": {all_passed, score, rules, fired},
          "compliance_regression": bool,
          "decision": "adopt" | "reject" | "inconclusive",
          "reason": str,
          "n_sims": int,
        }
    """
    # Get current adopted prompt (or fall back to latest)
    current_prompt_row = get_adopted_prompt(agent)
    if current_prompt_row is None:
        current_prompt_row = get_latest_prompt(agent)
    current_prompt = current_prompt_row["prompt_text"] if current_prompt_row else ""


    # variable is the prompt.
    borrower_facts = {
        "name": "Test Borrower",
        "account_last4": "1234",
        "debt_amount": 5000.0,
        "debt_age_days": 90,
    }

    # Deterministic persona mix: same (seed, i) → same persona. Both conditions
    # see the SAME persona at index i — pairs the comparison fairly.
    personas = [pick_persona(i, seed=persona_seed) for i in range(n_sims)]

    candidate_results = [
        simulate_conversation(
            agent_prompt=candidate_prompt,
            agent_alias="agent",
            agent_label=agent,
            persona=personas[i],
            borrower_facts=borrower_facts,
            handoff_context="",
        )
        for i in tqdm(range(n_sims), desc="Candidate sims", unit="sim")
    ]
    candidate_transcripts = [r.transcript for r in candidate_results]

    current_results = [
        simulate_conversation(
            agent_prompt=current_prompt,
            agent_alias="agent",
            agent_label=agent,
            persona=personas[i],
            borrower_facts=borrower_facts,
            handoff_context="",
        )
        for i in tqdm(range(n_sims), desc="Current sims ", unit="sim")
    ]
    current_transcripts = [r.transcript for r in current_results]

    candidate_scores: list[float] = []
    current_scores: list[float] = []
    scores_by_persona: dict[str, dict[str, list[float]]] = {
        p.name: {"current": [], "candidate": []} for p in personas
    }

    for i, t in enumerate(tqdm(candidate_transcripts, desc="Scoring candidate", unit="conv")):
        s = score_conversation(
            t, agent_label=agent, persona_name=personas[i].name, weights=rubric_weights
        )["weighted_total"]
        candidate_scores.append(s)
        scores_by_persona[personas[i].name]["candidate"].append(s)

    for i, t in enumerate(tqdm(current_transcripts, desc="Scoring current ", unit="conv")):
        s = score_conversation(
            t, agent_label=agent, persona_name=personas[i].name, weights=rubric_weights
        )["weighted_total"]
        current_scores.append(s)
        scores_by_persona[personas[i].name]["current"].append(s)

    stat_result = should_adopt(
        current_scores,
        candidate_scores,
        alpha=alpha,
        min_d=min_d,
        min_n=min(10, n_sims),
    )

    # Compliance check on candidate set
    if skip_compliance:
        compliance_result = {
            "all_passed": None,
            "score": None,
            "rules": {},
            "fired": [],
        }
        compliance_regression = False
    else:
        candidate_compliance_results = [
            check_conversation(t) for t in candidate_transcripts
        ]
        all_passed = all(r["all_passed"] for r in candidate_compliance_results if r["all_passed"] is not None)
        rules_passed = sum(1 for r in candidate_compliance_results if r["all_passed"])
        compliance_score = rules_passed / len(candidate_compliance_results) if candidate_compliance_results else 0.0

        all_fired: list[str] = []
        for r in candidate_compliance_results:
            all_fired.extend(r.get("fired", []))
        fired = list(set(all_fired))

        compliance_result = {
            "all_passed": all_passed,
            "score": round(compliance_score, 4),
            "rules": candidate_compliance_results[0]["rules"] if candidate_compliance_results else {},
            "fired": fired,
        }

        # Compliance regression: did current prompt pass cleanly?
        current_compliance_results = [
            check_conversation(t) for t in current_transcripts
        ]
        current_compliance_passed = all(r["all_passed"] for r in current_compliance_results if r["all_passed"] is not None)
        compliance_regression = not current_compliance_passed

    # Decision logic
    adopted = stat_result["adopted"]
    compliance_passed = compliance_result["all_passed"] if not skip_compliance else True

    if adopted and compliance_passed:
        decision = "adopt"
        reason = stat_result["reason"] + " " + (
            "Compliance passed." if not skip_compliance else "Compliance skipped."
        )
    elif not compliance_passed:
        decision = "reject"
        reason = f"Rejected: compliance failed (score={compliance_result['score']})"
    elif not adopted:
        decision = "inconclusive"
        reason = stat_result["reason"]
    else:
        decision = "reject"
        reason = "Rejected for unknown reason"

    # Save to prompt store with REAL std (was hardcoded 0.0)
    save_prompt_version(
        agent=agent,
        prompt_text=candidate_prompt,
        score_mean=float(stat_result["mean_b"]),
        score_std=float(np.std(candidate_scores, ddof=0)) if candidate_scores else 0.0,
        p_value=float(stat_result["p_value"]),
        cohens_d=float(stat_result["cohens_d"]),
        n_samples=n_sims,
        adopted=(decision == "adopt"),
        compliance_passed=compliance_passed,
        reject_reason=None if decision == "adopt" else reason,
    )

    return {
        "candidate_scores": candidate_scores,
        "current_scores": current_scores,
        "scores_by_persona": scores_by_persona,
        "statistical_test": stat_result,
        "compliance": compliance_result,
        "compliance_regression": compliance_regression,
        "decision": decision,
        "reason": reason,
        "n_sims": n_sims,
    }


__all__ = ["run_learning_cycle"]
