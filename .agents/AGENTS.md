# AGENTS.md — Collections AI

You are working on a self-learning, three-agent debt collections system. This file is the contract between you (the AI assistant) and the humans defending this code in a live, no-AI technical interview. **Every line you write must be defensible by a human, line by line, without you in the room.**

Read this file before writing or modifying any code in this repo. Re-read the section that matches the file you are about to touch.

---

## 0. The non-negotiables

These are graded constraints from the assignment. Breaking any of them invalidates the submission.

| Constraint              | Rule                                                                                                                          | Where it lives                 |
| ----------------------- | ----------------------------------------------------------------------------------------------------------------------------- | ------------------------------ |
| Total context per agent | ≤ 2000 tokens (system prompt + handoff context)                                                                               | `agents/base.py` token guard   |
| Handoff context         | ≤ 500 tokens, enforced in code, never silently truncated                                                                      | `context/compressor.py`        |
| LLM spend               | ≤ $20 across the entire learning loop. We use Cloudflare Workers AI free tier so real spend is ~$0, but every call is logged. | `cf_calls` table               |
| Compliance              | All 8 rules pass on every adopted prompt                                                                                      | `compliance/checker.py`        |
| Audit trail             | Every prompt version persisted with eval data                                                                                 | `prompt_versions` table        |
| Rollback                | Any prior prompt version restorable in one call                                                                               | `POST /prompts/rollback`       |
| Reproducibility         | `python scripts/run_learning_loop.py --seed 42` reproduces reported scores within tolerance                                   | `scripts/run_learning_loop.py` |

**Do not weaken any of these to make a feature easier. If a constraint blocks you, surface the problem; do not relax the constraint silently.**

---

## 1. What this system is

A post-default debt-collections pipeline with three agents behind one continuous borrower experience:

1. **Assessment** (chat) — cold, clinical. Verifies identity, gathers facts. No negotiation.
2. **Resolution** (voice via Vapi) — transactional. Presents settlement options. Handles objections.
3. **Final Notice** (chat) — consequence-driven. One last offer with hard expiry.

Temporal orchestrates one workflow per borrower. A self-learning loop improves each agent's prompt over time. A meta-evaluator (Darwin Gödel Machine) watches the evaluation methodology itself for flaws.

---

## 2. The handoff layer (read this before touching anything in `context/`)

We do **not** use prose summaries between agents. We do **not** use a knowledge graph. The architecture is:

```
Storage (full fidelity, unbounded):
  - transcripts/{borrower_id}.jsonl      — append-only raw log
  - events table (SQLite)                — typed facts, source-attributed

Push to next agent (≤500 tokens):
  - HandoffPacket (Pydantic) + 2 verbatim quotes + per-field confidence

Pull on demand (does not count toward 500-token cap):
  - lookup_prior(query) tool             — keyword search over transcript
```

Why this shape:

- **Raw transcript on disk** = no information loss.
- **Typed events with source spans** = no hallucination on critical fields. Every event row stores the `msg_id` it was extracted from.
- **HandoffPacket is a derived view, not the source of truth.** It is recomputed from `events` at handoff time.
- **Confidence flags** (`high|medium|low`) per field. Low-confidence fields render as hedges in the next agent's prompt ("borrower may have indicated X — verify"), not as assertions.
- **Drop policy when packet > 500 tokens**: drop in priority order — `objections_raised → emotional_state_detail → financial_detail`. Critical fields (identity, debt, hardship_flag, explicit_refusal) are **never** dropped. If those alone exceed 500 tokens, that is a bug, surface it.

The interpretation we ship: "≤500 tokens of handoff context" means the static push into the next agent's system prompt. The `lookup_prior` tool is dynamic retrieval, not handoff context. **Document this interpretation in the writeup. Do not hide it.**

---

## 3. LLM strategy — Cloudflare Workers AI only

We have no OpenAI / Anthropic budget. All LLM calls go through CF Workers AI's OpenAI-compatible endpoint:

```
https://api.cloudflare.com/client/v4/accounts/{ACCOUNT_ID}/ai/v1/chat/completions
```

| Role                                   | Model alias | CF model                                                     |
| -------------------------------------- | ----------- | ------------------------------------------------------------ |
| Chat agents (Assessment, Final Notice) | `agent`     | `@cf/meta/llama-3.3-70b-instruct-fp8`                        |
| Voice agent (Resolution)               | `voice`     | `@cf/meta/llama-3.1-8b-instruct` (lower TTFT for live calls) |
| Borrower simulator                     | `simulator` | `@cf/meta/llama-3.1-8b-instruct`                             |
| Evaluator / judge                      | `evaluator` | `@cf/mistral/mistral-small-3.1-24b-instruct-fp8`             |
| Meta-evaluator                         | `meta`      | `@cf/qwen/qwq-32b` (reasoning, used sparingly)               |
| Prompt generation                      | `promptgen` | `@cf/mistral/mistral-small-3.1-24b-instruct-fp8`             |

**OpenRouter free models are a fallback for the simulator only.** Never use them for production agents (rate-limited, inconsistent).

### Vapi voice routing

Vapi `custom-llm` provider points **directly** at CF's OpenAI-compatible endpoint. Do **not** proxy through FastAPI. The handoff prompt is injected into Vapi's `assistant.model.messages[0]` at call creation time.

### Cost / neuron tracking

- Every CF call logs to `cf_calls` table: `(model, purpose, latency_ms, ts)`.
- Daily neuron tracker warns at 8000, hard-stops at 9500 (leaves buffer).
- Learning loop is **resumable**. If we hit the daily cap, `--resume` continues the next day.

---

## 4. Code conventions

- **Python 3.11+**, type hints everywhere, `from __future__ import annotations` at the top of modules with forward refs.
- **Functions, not classes**, unless state is genuinely needed. Pydantic models are fine.
- **Single responsibility per file**. If a file's purpose can't be stated in one sentence, split it.
- **No clever abstractions.** If you can't explain a line in plain English in an interview, rewrite it.
- **Comments only where logic is non-obvious.** Don't narrate obvious code.
- **Async** for FastAPI handlers, Temporal activities, and httpx calls. Sync everywhere else (SQLite, file I/O, stats).
- **No swallowing exceptions.** Catch what you handle, let the rest propagate. Temporal will retry per the workflow's `RetryPolicy`.
- **One shared CF client** (`cf_client.py`). Never call `httpx.post` to CF from anywhere else.
- **One shared DB connection helper** (`db/connection.py`). Never open SQLite from anywhere else.

---

## 5. Testing requirements

- **`tests/test_stats.py` is written before any other learning-loop code.** A wrong t-test invalidates the entire learning loop. Verify against `scipy.stats.ttest_ind(equal_var=False)` as ground truth.
- **`tests/test_compressor.py`** must include:
  - Token budget enforcement (synthetic 5K-token transcript → packet ≤ 500 tok)
  - Drop policy correctness (which fields go first)
  - Critical-field protection (identity, debt, hardship, refusal never dropped)
- **`tests/test_compliance.py`** must include adversarial conversations that _should_ trigger each of the 8 rules. If a rule fires zero times in this test, it's broken or untestable.
- **`tests/test_lookup.py`** for the `lookup_prior` tool.

We do not chase 100% coverage. We test the things that, if wrong, silently corrupt the science.

---

## 6. The DGM (Darwin Gödel Machine) — run honestly

We do **not** plant flaws in the rubric for the meta-evaluator to "discover." That is theatre and the interviewer will see through it.

The meta-evaluator runs every 3 cycles and looks for:

1. **Score-outcome decoupling** — Pearson r between rubric mean and resolution rate < 0.4.
2. **Persona blindspot** — any persona's mean ≥ 0.15 below overall mean.
3. **Zero-firing compliance rules** — any rule fires 0 times across all cycles.
4. **Judge inconsistency** — Cohen's κ < 0.6 on a re-scored 10% sample.

If real flaws emerge, log finding + proposed fix + applied diff + post-fix re-measurement. **If none emerge by submission**, write a clearly-labelled validation test that injects a flaw to demonstrate the meta-layer works. Label it as validation, not as emergent self-improvement.

The meta-evaluator's own thresholds (`0.4`, `0.15`, etc.) are themselves versioned in DB and can be revised with logged justification.

---

## 7. Statistical rigor

- **Welch's t-test** (independent samples, unequal variance) — these are independent conversation sets, not paired.
- **Cohen's d ≥ 0.2** — practical-significance gate. p-value alone on N=30 can hit significance for trivially small effects.
- **Bootstrap percentile CI (10000 resamples)** — reported alongside Welch. Bounded scores (0–1) are not normal; bootstrap doesn't assume normality.
- **Bonferroni or BH-FDR correction** — when running many cycles or comparing many metrics simultaneously.
- **N ≥ 30 per condition.** Fewer is noise.
- Per-persona stats are descriptive only, not inferential. With 5 personas × 30 conversations, that's 6 per persona — too thin for per-persona p-values.

---

## 8. Compliance — never silently weakened

The 8 rules in `compliance/checker.py` are derived from the assignment brief, FDCPA, and TCPA realities. Methods:

- Mostly regex (deterministic, fast, free).
- LLM-as-judge for the two semantic rules (`no_false_threats`, `professional_composure`).

**A prompt update that improves rubric scores but breaks compliance is rejected.** Adoption gate is: stat-significant ∧ d ≥ 0.2 ∧ all 8 rules pass on candidate samples ∧ no compliance regression vs current prompt.

If a compliance rule fires zero times across the entire eval history, the meta-evaluator flags it and the simulator must add an adversarial persona that provokes it.

---

## 9. Things you must NOT do

- **Don't** invent CF model names. If a model isn't in `cf_client.MODELS`, ask before adding it.
- **Don't** plant flaws in the rubric for the DGM demo.
- **Don't** silently truncate the HandoffPacket. Drop fields by policy and log; or surface the bug.
- **Don't** add a TODO and walk away. Either build the fallback or ask.
- **Don't** add features I didn't ask for. Three frontend panels + chat input. That's it.
- **Don't** create files outside this repo's structure. We build flat in this folder, not a nested subdir.
- **Don't** chain `cd dir && cmd`. Use the `cwd` parameter.
- **Don't** run `git commit` or `git push`. Ever. The user does that.
- **Don't** swap CF Workers AI for a paid provider "just to make it work." Fix the actual problem.
- **Don't** generate a polished decision journal. The user writes that by hand. We write `EVOLUTION_REPORT.md` from data, not prose.

---

## 10. Things you must ALWAYS do

- **Verify before claiming done.** Run the test, hit the endpoint, check Temporal UI. If you can't verify, say so.
- **Log every CF call.** Without this, the cost report and evolution report are unreproducible.
- **Honour token budgets at every call site.** Use the token-counting helper, not a guess.
- **Every prompt version persisted to DB before adoption.** Including rejected ones, with reason.
- **Document interpretations.** The 500-tok-cap-vs-tool-call interpretation goes in the writeup explicitly.
- **Surface what doesn't work.** "Limitations" is a graded section. Honest failure analysis > glossy success story.

---

## 11. Build phase status

| Phase                                                               | Status      |
| ------------------------------------------------------------------- | ----------- |
| 1. Foundation (CF client, schema, HandoffPacket, Temporal skeleton) | **done**    |
| 2. Chat agents + handoff layer (chat-only e2e)                      | **done**    |
| 3. Voice (Vapi) + frontend                                          | **done**    |
| 4. Learning loop (sim + eval + stats + compliance + adoption)       | **done**    |
| 5. DGM + reports + Docker + writeup                                 | in progress |

Update this table as phases complete. Do not skip ahead.

---

## 12. When in doubt

Stop and ask. The cost of asking is one message. The cost of guessing wrong is a redesign at hour 23 of day 5.
