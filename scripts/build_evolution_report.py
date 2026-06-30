"""Generate EVOLUTION_REPORT.md from raw artefacts.

Pulls from:
  - SQLite tables: prompt_versions, meta_findings, cf_calls
  - data/scores/{agent}_scores.csv  (per-conversation scores)
  - data/dgm/validation_run.json    (DGM validation run)

Output: EVOLUTION_REPORT.md at repo root.

This script is read-only over the artefacts; safe to re-run.
"""

from __future__ import annotations

import csv
import json
import sys
from collections import defaultdict
from pathlib import Path
from statistics import mean, stdev

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.db.connection import get_db


REPO = Path(__file__).resolve().parent.parent
SCORES_DIR = REPO / "data" / "scores"
DGM_FILE = REPO / "data" / "dgm" / "validation_run.json"
OUT = REPO / "EVOLUTION_REPORT.md"

AGENTS = ["assessment", "resolution", "final_notice"]


def _read_scores_csv(agent: str) -> list[dict]:
    """Read score CSVs. Tolerates both formats:
       - new: cycle,index,score,condition (with header)
       - old: cycle,index,score (no header, no condition)
    """
    path = SCORES_DIR / f"{agent}_scores.csv"
    if not path.exists():
        return []
    with open(path) as f:
        first = f.readline().strip()
        f.seek(0)
        if first.startswith("cycle"):
            return list(csv.DictReader(f))
        rows = []
        for line in f:
            parts = line.strip().split(",")
            if len(parts) >= 3:
                rows.append({
                    "cycle": parts[0],
                    "index": parts[1],
                    "score": parts[2],
                    "condition": parts[3] if len(parts) > 3 else "candidate",
                })
        return rows


def _prompt_versions(agent: str) -> list[dict]:
    with get_db() as db:
        rows = db.execute(
            """SELECT version, score_mean, score_std, p_value, cohens_d,
                      n_samples, adopted, compliance_passed, reject_reason,
                      datetime(created_at) AS created_at
               FROM prompt_versions WHERE agent = ?
               ORDER BY version ASC""",
            (agent,),
        ).fetchall()
    return [dict(r) for r in rows]


def _meta_findings() -> list[dict]:
    with get_db() as db:
        rows = db.execute(
            """SELECT flaw, evidence, proposed_fix, severity,
                      datetime(created_at) AS created_at
               FROM meta_findings ORDER BY id ASC"""
        ).fetchall()
    return [dict(r) for r in rows]


def _cf_call_summary() -> dict:
    """Aggregate cf_calls into a cost-style breakdown.

    Cloudflare Workers AI is billed in 'Neurons'; we don't get exact neuron
    counts back per call, so we report counts and latency totals as the most
    honest available proxy. Free tier provides 10k Neurons/day.
    """
    with get_db() as db:
        rows = db.execute(
            "SELECT model, purpose, COUNT(*) AS n, SUM(latency_ms) AS total_ms "
            "FROM cf_calls GROUP BY model, purpose ORDER BY n DESC"
        ).fetchall()
        total = db.execute("SELECT COUNT(*) AS n, SUM(latency_ms) AS total_ms FROM cf_calls").fetchone()
    return {"per_model_purpose": [dict(r) for r in rows], "total": dict(total)}


def _score_block(rows: list[dict]) -> str:
    """Per-cycle, per-condition stats: mean / std / n. Plain markdown table."""
    if not rows:
        return "_No score data._\n"
    by_cycle: dict[tuple[str, str], list[float]] = defaultdict(list)
    for r in rows:
        by_cycle[(r["cycle"], r["condition"])].append(float(r["score"]))

    lines = ["| cycle | condition | n | mean | std |", "|---|---|---|---|---|"]
    for (cycle, cond), scores in sorted(by_cycle.items()):
        s = f"{stdev(scores):.4f}" if len(scores) > 1 else "n/a"
        lines.append(f"| {cycle} | {cond} | {len(scores)} | {mean(scores):.4f} | {s} |")
    return "\n".join(lines) + "\n"


def _versions_block(versions: list[dict]) -> str:
    if not versions:
        return "_No prompt versions recorded._\n"
    lines = ["| v | mean | std | p | d | n | adopted | compliance | reject_reason |",
             "|---|---|---|---|---|---|---|---|---|"]
    for v in versions:
        def f(x, fmt="{:.4f}"):
            return fmt.format(x) if isinstance(x, (int, float)) else "–"
        lines.append(
            f"| {v['version']} "
            f"| {f(v['score_mean'])} | {f(v['score_std'])} "
            f"| {f(v['p_value'])} | {f(v['cohens_d'])} "
            f"| {v['n_samples'] or '–'} "
            f"| {'✅' if v['adopted'] else '❌'} "
            f"| {'✅' if v['compliance_passed'] else '❌'} "
            f"| {(v['reject_reason'] or '')[:60]} |"
        )
    return "\n".join(lines) + "\n"


def _dgm_block() -> str:
    if not DGM_FILE.exists():
        return "_DGM validation has not been run; execute `uv run python scripts/dgm_validation.py`._\n"
    with open(DGM_FILE) as f:
        d = json.load(f)
    lines = [
        f"**Framing**: {d['framing']}\n",
        f"Cycles supplied: {len(d['input_cycles'])}.\n",
        f"Expected flaws: {', '.join(d['expected_flaws'])}.\n",
        "Findings emitted by the meta-evaluator on the planted-flaw input:\n",
    ]
    for f_ in d["findings"]:
        lines.append(f"- **[{f_['severity']}] {f_['flaw']}**")
        lines.append(f"  - evidence: {f_['evidence']}")
        lines.append(f"  - proposed fix: {f_['proposed_fix']}")
    return "\n".join(lines) + "\n"


def _meta_block(findings: list[dict]) -> str:
    if not findings:
        return "_No meta-evaluator findings recorded yet._\n"
    lines = ["| ts | severity | flaw | evidence | proposed_fix |",
             "|---|---|---|---|---|"]
    for f in findings:
        ev = (f["evidence"] or "").replace("|", "\\|").replace("\n", " ")
        fix = (f["proposed_fix"] or "").replace("|", "\\|").replace("\n", " ")
        lines.append(
            f"| {f['created_at']} | {f['severity']} | {f['flaw']} | {ev[:120]} | {fix[:120]} |"
        )
    return "\n".join(lines) + "\n"


def _cost_block(summary: dict) -> str:
    total = summary["total"]
    n = total["n"] or 0
    ms = total["total_ms"] or 0
    lines = [
        f"- Total CF Workers AI calls logged: **{n}**",
        f"- Total latency across all calls: **{ms/1000:.1f}s** ({ms} ms)",
        f"- USD spend: **$0.00** (Cloudflare Workers AI free tier; budget cap was $20)",
        "",
        "Breakdown by (model, purpose):",
        "",
        "| model | purpose | n | total_ms |",
        "|---|---|---|---|",
    ]
    for r in summary["per_model_purpose"]:
        lines.append(
            f"| {r['model']} | {r['purpose']} | {r['n']} | {r['total_ms'] or 0} |"
        )
    return "\n".join(lines) + "\n"


def main() -> int:
    out = []
    out.append("# Evolution Report\n")
    out.append("Auto-generated by `scripts/build_evolution_report.py`. Do not hand-edit.\n")

    # Per-agent
    for agent in AGENTS:
        out.append(f"## Agent: {agent}\n")
        out.append("### Prompt versions\n")
        out.append(_versions_block(_prompt_versions(agent)))
        out.append("\n### Per-cycle score distribution (raw)\n")
        out.append(_score_block(_read_scores_csv(agent)))
        out.append("\n")

    # Meta findings
    out.append("## Meta-evaluator findings (audit trail)\n")
    out.append(_meta_block(_meta_findings()))
    out.append("\n")

    # DGM validation
    out.append("## Darwin–Gödel-Machine demonstration\n")
    out.append(_dgm_block())
    out.append("\n")

    # Cost
    out.append("## Cost breakdown\n")
    out.append(_cost_block(_cf_call_summary()))

    OUT.write_text("\n".join(out))
    print(f"wrote {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
