"""Run the learning loop for all agents, with meta-evaluator hook.

Per AGENTS.md §7:
  - Runs `--cycles` cycles per agent.
  - Every 3 cycles (across all agents), invokes the meta-evaluator on the
    accumulated cycle history. Findings persist to `meta_findings`.
  - Exports per-conversation scores to data/scores/*.csv and prompt versions
    to data/prompts/*.json for the evolution report.

Usage:
    uv run python scripts/run_learning_loop.py [--seed 42] [--cycles 1] [--resume] [--dry-run]

Options:
    --seed SEED        Random seed for reproducibility (default: 42)
    --cycles N         Cycles per agent (default: 1)
    --agents A,B,C     Comma list (default: assessment,resolution,final_notice)
    --resume           Resume from last saved state
    --dry-run          Skip actual LLM calls (mocked sims/scores/compliance)
    --meta-every N     Run meta-evaluator every N total cycles (default: 3)
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.db.connection import get_db
from backend.learning.loop import run_learning_cycle
from backend.learning.meta_evaluator import run_meta_evaluator
from backend.learning.prompt_store import get_latest_prompt, list_versions


def export_scores(scores: list[float], agent: str, cycle: int, label: str) -> None:
    """Export scores to CSV. Columns: cycle,index,score,condition."""
    data_dir = Path("data/scores")
    data_dir.mkdir(parents=True, exist_ok=True)
    csv_path = data_dir / f"{agent}_scores.csv"
    if not csv_path.exists():
        csv_path.write_text("cycle,index,score,condition\n")
    with open(csv_path, "a") as f:
        for i, score in enumerate(scores):
            f.write(f"{cycle},{i},{score},{label}\n")


def export_prompts(agent: str) -> None:
    """Export prompt versions to JSON (one file per version)."""
    data_dir = Path("data/prompts")
    data_dir.mkdir(parents=True, exist_ok=True)
    for v in list_versions(agent):
        json_path = data_dir / f"{agent}_v{v['version']}.json"
        with open(json_path, "w") as f:
            json.dump({
                "version": v["version"],
                "prompt_text": v["prompt_text"],
                "score_mean": v["score_mean"],
                "score_std": v["score_std"],
                "p_value": v["p_value"],
                "cohens_d": v["cohens_d"],
                "n_samples": v["n_samples"],
                "adopted": bool(v["adopted"]),
                "compliance_passed": bool(v["compliance_passed"]),
                "reject_reason": v["reject_reason"],
            }, f, indent=2)


def export_meta_findings(findings: list[dict], cycle_index: int) -> None:
    """Append meta-evaluator findings to JSONL audit trail."""
    data_dir = Path("data/meta")
    data_dir.mkdir(parents=True, exist_ok=True)
    out = data_dir / "findings.jsonl"
    with open(out, "a") as f:
        for fnd in findings:
            f.write(json.dumps({"cycle_index": cycle_index, **fnd}) + "\n")


def get_last_agent() -> str | None:
    with get_db() as db:
        row = db.execute(
            "SELECT agent FROM prompt_versions ORDER BY id DESC LIMIT 1"
        ).fetchone()
        return row["agent"] if row else None


def _dry_run_cycle(agent: str, candidate_prompt: str) -> dict:
    """Run a learning cycle with all LLM calls mocked. Used for plumbing tests."""
    from backend.learning.simulator import SimResult

    mock_transcript = [
        {"role": "assistant", "content": "mock"},
        {"role": "user", "content": "mock"},
    ]
    sim_result = SimResult(
        borrower_id="dry-run",
        persona="cooperative",
        agent_label=agent,
        transcript=mock_transcript,
        n_turns=2,
        ended_naturally=False,
    )
    score_payload = {
        "scores": {k: 0.6 for k in [
            "resolution_rate", "compliance_score", "handoff_quality",
            "tone_appropriateness", "information_accuracy",
        ]},
        "weighted_total": 0.6,
        "justification": "mock",
        "weights": {},
        "raw": "",
    }
    with patch("backend.learning.loop.simulate_conversation", return_value=sim_result), \
         patch("backend.learning.loop.score_conversation", return_value=score_payload), \
         patch("backend.learning.loop.check_conversation",
               return_value={"all_passed": True, "score": 1.0, "rules": {}, "fired": []}):
        return run_learning_cycle(
            agent=agent,
            candidate_prompt=candidate_prompt,
            n_sims=30,
            alpha=0.05,
            min_d=0.2,
        )


def main(seed: int, cycles: int, agents: list[str], resume: bool, dry_run: bool, meta_every: int) -> None:
    random.seed(seed)

    if resume:
        last_agent = get_last_agent()
        if last_agent and last_agent in agents:
            start_idx = agents.index(last_agent) + 1
            agents = agents[start_idx:] + agents[:start_idx]
            print(f"Resuming from {last_agent}, remaining order: {agents}")

    history: list[dict] = []
    total_cycle_index = 0

    for cycle in range(1, cycles + 1):
        for agent in agents:
            total_cycle_index += 1
            print(f"\n=== cycle {cycle} agent={agent} (global #{total_cycle_index}) ===")

            current = get_latest_prompt(agent)
            current_prompt = current["prompt_text"] if current else ""
            if current:
                print(f"Current prompt v{current['version']}: {current_prompt[:80]}...")
            else:
                print("No prior prompt; starting from empty baseline.")

            if dry_run:
                result = _dry_run_cycle(agent, current_prompt)
            else:
                result = run_learning_cycle(
                    agent=agent,
                    candidate_prompt=current_prompt,
                    n_sims=30,
                    alpha=0.05,
                    min_d=0.2,
                    persona_seed=seed,
                )

            print(f"Decision: {result['decision']}  ({result['reason']})")
            cs = result["candidate_scores"]
            curs = result["current_scores"]
            print(f"Candidate mean={sum(cs)/len(cs):.4f}  Current mean={sum(curs)/len(curs):.4f}")

            export_scores(cs, agent, cycle, "candidate")
            export_scores(curs, agent, cycle, "current")
            export_prompts(agent)

            history.append({"agent": agent, "cycle": cycle, **result})

            # Hook: meta-evaluator every N global cycles
            if meta_every > 0 and total_cycle_index % meta_every == 0:
                print(f"\n--- meta-evaluator running (after {total_cycle_index} cycles) ---")
                findings = run_meta_evaluator(history, judge_kappa=None, persist=True)
                if findings:
                    for f in findings:
                        print(f"  [{f['severity']}] {f['flaw']}: {f['evidence']}")
                else:
                    print("  no flaws detected")
                export_meta_findings(findings, total_cycle_index)

    print(f"\nDone. {total_cycle_index} cycle(s) total.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run learning loop")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--cycles", type=int, default=1, help="cycles per agent")
    parser.add_argument("--agents", type=str, default="assessment,resolution,final_notice",
                        help="comma-separated agent list")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--meta-every", type=int, default=3,
                        help="run meta-evaluator every N global cycles (0 disables)")

    args = parser.parse_args()
    main(
        seed=args.seed,
        cycles=args.cycles,
        agents=[a.strip() for a in args.agents.split(",") if a.strip()],
        resume=args.resume,
        dry_run=args.dry_run,
        meta_every=args.meta_every,
    )
