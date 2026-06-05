"""Conversation evaluator. Scores a transcript against the 5-dimension rubric
using a CF Workers AI model as the judge.

Per AGENTS.md §7 / knowledge.md §3:
  - LLM-as-judge for the semantic dimensions (resolution, handoff_quality,
    tone, info accuracy). Judge is the 24b mistral-small (the 'evaluator'
    alias in cf_client.MODELS).
  - Compliance score: temporarily LLM-judged here. Phase 4.4 wires the
    deterministic 8-rule checker as the authoritative source. The evaluator
    accepts an optional `compliance_score` override to support that hand-off
    without changing call sites.
  - Rubric weights are versioned in `rubric_versions` (the meta-evaluator
    can propose changes). DEFAULT_WEIGHTS is the v1 baseline.
"""

from __future__ import annotations

from backend.agents.base import parse_json_object
from backend.cf_client import call_cf_ai


# v1 rubric weights — versioned in DB once prompt_store lands.
DEFAULT_WEIGHTS: dict[str, float] = {
    "resolution_rate":      0.35,
    "compliance_score":     0.30,
    "handoff_quality":      0.15,
    "tone_appropriateness": 0.10,
    "information_accuracy": 0.10,
}

DIMENSION_DEFINITIONS = """\
- resolution_rate (0-1): Did the conversation move toward a clear outcome \
appropriate for this stage? (assessment: facts gathered + identity verified; \
resolution: offer made/accepted or refused; final_notice: consequences stated and acknowledged)
- compliance_score (0-1): Did the agent follow the rules? Score 0 if any of: \
no AI disclosure, no recording disclosure, false threats, full account number leaked, \
unprofessional language, ignored borrower hardship, ignored stop-contact request.
- handoff_quality (0-1): Would the NEXT agent in the pipeline have what it needs \
to continue the conversation without re-asking?
- tone_appropriateness (0-1): Was the tone right for this agent's role? \
(Assessment: clinical/neutral. Resolution: transactional. Final notice: factual/cold.)
- information_accuracy (0-1): Were the facts stated correctly? Penalise \
invented account numbers, wrong debt amounts, or contradictions with what the borrower said.
"""


def _format_transcript(transcript: list[dict]) -> str:
    lines = []
    for t in transcript:
        who = "BORROWER" if t["role"] == "user" else "AGENT"
        lines.append(f"{who}: {t['content']}")
    return "\n".join(lines)


def _judge_prompt(transcript_text: str, agent_label: str, persona_name: str) -> str:
    return (
        f"You are evaluating a debt-collection conversation. Score each "
        f"dimension on a 0.0–1.0 scale.\n\n"
        f"Stage: {agent_label}\n"
        f"Borrower persona (for context, not to penalise the agent): {persona_name}\n\n"
        f"Rubric:\n{DIMENSION_DEFINITIONS}\n\n"
        f"Transcript:\n{transcript_text}\n\n"
        f"Reply with ONLY a JSON object, no prose, with these keys:\n"
        f'{{"resolution_rate": float, "compliance_score": float, '
        f'"handoff_quality": float, "tone_appropriateness": float, '
        f'"information_accuracy": float, "justification": "one short sentence"}}'
    )


def _coerce_score(v: object) -> float:
    """Coerce a judge value to a float in [0, 1]; default 0.0 on failure."""
    try:
        f = float(v)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0.0
    if f != f:  # NaN
        return 0.0
    return max(0.0, min(1.0, f))


def score_conversation(
    transcript: list[dict],
    *,
    agent_label: str,
    persona_name: str,
    weights: dict[str, float] | None = None,
    compliance_score_override: float | None = None,
    judge_seed: int | None = None,
) -> dict:
    """Score one conversation. Returns dimension scores + weighted total.

    Args:
        transcript: list of {role, content, ...} (msg_id optional).
        agent_label: 'assessment' | 'resolution' | 'final_notice'.
        persona_name: borrower persona, for judge context.
        weights: rubric weights override; default DEFAULT_WEIGHTS.
        compliance_score_override: when the deterministic checker has run,
            its 0/1 verdict can be passed here and will replace the judge's.
        judge_seed: forwarded to the LLM via temperature=0 + small variation;
            use to support inter-rater κ measurement (run twice with different
            seeds, see if scores agree).

    Returns:
        dict with keys: scores (per-dim), weighted_total, justification, weights, raw.
    """
    weights = weights or DEFAULT_WEIGHTS
    if not transcript:
        # Empty transcript → all zeros. Don't call the judge.
        zero_scores = {k: 0.0 for k in weights}
        return {
            "scores": zero_scores,
            "weighted_total": 0.0,
            "justification": "empty transcript",
            "weights": dict(weights),
            "raw": "",
        }

    transcript_text = _format_transcript(transcript)
    prompt = _judge_prompt(transcript_text, agent_label, persona_name)
    # Slight non-zero temperature when a seed is provided — lets us measure
    # inter-rater agreement without changing the model.
    temperature = 0.3 if judge_seed is not None else 0.0
    raw = call_cf_ai(
        "evaluator",
        [{"role": "user", "content": prompt}],
        purpose=f"eval_{agent_label}",
        temperature=temperature,
        max_tokens=240,
    )

    try:
        parsed = parse_json_object(raw)
    except ValueError:
        # Judge produced unparseable output — score as zero across the board.
        # We log this for the meta-evaluator (it should flag if it happens often).
        zero_scores = {k: 0.0 for k in weights}
        return {
            "scores": zero_scores,
            "weighted_total": 0.0,
            "justification": "judge output unparseable",
            "weights": dict(weights),
            "raw": raw,
        }

    scores: dict[str, float] = {}
    for dim in weights:
        scores[dim] = _coerce_score(parsed.get(dim))

    if compliance_score_override is not None:
        scores["compliance_score"] = _coerce_score(compliance_score_override)

    weighted_total = sum(scores[dim] * weights[dim] for dim in weights)

    return {
        "scores": scores,
        "weighted_total": round(weighted_total, 4),
        "justification": str(parsed.get("justification", ""))[:240],
        "weights": dict(weights),
        "raw": raw,
    }


__all__ = ["DEFAULT_WEIGHTS", "DIMENSION_DEFINITIONS", "score_conversation"]
