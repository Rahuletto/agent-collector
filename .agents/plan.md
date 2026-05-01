# plan.md — Build Tasks

Status legend: `[ ]` todo · `[~]` in progress · `[x]` done · `[!]` blocked

Phases gate each other. Don't skip ahead. Update this file as work completes.
Cross-references: see `AGENTS.md` for non-negotiables, `SKILL.md` for workflow rules, `knowledge.md` for domain/technical context.

---

## Phase 0 — Project skeleton  ·  done

- [x] `.agents/AGENTS.md`, `.agents/SKILL.md`, `.agents/knowledge.md`
- [x] Directory tree (`backend/`, `frontend/`, `data/`, `scripts/`, `tests/`)
- [x] `.env.example`, `.gitignore`
- [x] `requirements.txt` (Python deps)
- [x] `README.md` stub (replaced fully in Phase 5)
- [x] `pyproject.toml` or pytest config (`pytest.ini`)
- [x] Python `__init__.py` files for package dirs

**Exit criterion**: `pip install -r requirements.txt` succeeds in a fresh venv. `pytest -q` runs (zero tests, no errors).

---

## Phase 1 — Foundation  ·  done

Deliverables: CF client + DB + HandoffPacket + Temporal skeleton.

### 1.1 CF Workers AI client
- [x] `backend/config.py` — load env, validate required keys
- [x] `backend/cf_client.py` — `call_cf_ai(model_alias, messages, purpose)` via OpenAI-compat endpoint, logs to `cf_calls`
- [x] `backend/openrouter_client.py` — fallback for simulator only (deferred until needed)
- [x] Smoke test: one call to `@cf/meta/llama-3.1-8b-instruct`, response printed, row in `cf_calls`

### 1.2 Database
- [x] `backend/db/schema.sql` — tables: `borrowers`, `conversations`, `events`, `prompt_versions`, `rubric_versions`, `meta_findings`, `cf_calls`
- [x] `backend/db/connection.py` — `get_db()` context manager, schema bootstrap on first open
- [x] Smoke test: open DB, list tables matches schema

### 1.3 Handoff layer schemas
- [x] `backend/context/schema.py` — `HandoffPacket`, `EmotionalState`, `IncomeBand`, confidence enums
- [x] `backend/context/events.py` — `write_event`, `latest_event`, `list_events`, `append_turn`, `read_transcript`, `lookup_prior`
- [ ] `tests/test_compressor.py` (skeleton) — token-budget fixtures (deferred to Phase 2 with real compressor)

### 1.4 Temporal skeleton
- [x] `backend/temporal_app/client.py` — workflow handle helpers
- [x] `backend/temporal_app/worker.py` — register workflow + stub activities
- [x] `backend/workflows/collections.py` — `CollectionsWorkflow` with full pipeline (stub activities)
- [x] `backend/activities/{assessment,resolution,final_notice,compress}.py` — stubs that log + return placeholders
- [ ] Docker compose entry for Temporal server + UI (deferred to Phase 5)
- [x] Smoke test: `scripts/seed_borrower.py` started workflow, all 5 activities fired, returned `LEGAL_REFERRAL`

**Exit criterion**: One `cf_calls` row written. Workflow runs to completion in Temporal UI with stub activities. All tables exist. **DONE.**

---

## Phase 2 — Chat agents + handoff (no voice yet)  ·  done

### 2.1 Agent base  ·  done
- [x] `backend/agents/base.py` — token guard, CF call wrapper, `lookup_prior` tool registration
- [x] Token-budget assertion at every system-prompt build site

### 2.2 Assessment agent (Agent 1)  ·  done
- [x] `backend/agents/assessment.py` — system prompt v1, chat loop, event extraction
- [x] `backend/activities/assessment.py` — wraps the chat loop, returns transcript + events written
- [x] Borrower message ingress: `POST /chat/{borrower_id}/message` → Temporal signal

### 2.3 Compressor (transcript → HandoffPacket)  ·  done
- [x] `backend/context/compressor.py` — extract fields with confidence, render to JSON, drop policy
- [x] `tests/test_compressor.py` — 19 tests: token cap, drop order, critical-field protection, edge cases

### 2.4 Final notice agent (Agent 3)  ·  done
- [x] `backend/agents/final_notice.py` — system prompt v1, reads packet, optional `lookup_prior`
- [x] `backend/activities/final_notice.py` — chat loop, returns resolution status

### 2.5 End-to-end chat flow  ·  done
- [x] Workflow wires Assessment → compress → Final Notice (Agent 2 stubbed for now)
- [x] FastAPI route: `POST /borrowers` starts the workflow
- [x] FastAPI route: `GET /conversations/{borrower_id}` returns transcript + packet

**Exit criterion**: Manual chat from CLI / curl can complete a chat-only run. HandoffPacket inspectable in DB. Token caps asserted in tests.

**Status**: Phase 2 complete. 20 tests passing.

---

## Phase 3 — Voice (Vapi) + frontend  ·  done

### 3.1 Vapi integration  ·  done
- [x] `backend/voice/vapi.py` — create call with system prompt + rendered packet, point `custom-llm` at CF
- [x] `backend/voice/webhook.py` — receive call-end webhook, write transcript, send Temporal signal
- [x] Resolution activity: trigger call, `await wait_condition` for signal, 30-min timeout fallback
- [x] Compressor extended: voice-call fields (`offer_made`, `offer_accepted`, `objections_raised`)

### 3.2 Public URL setup
- [ ] `cloudflared` service in docker-compose (skipped per user request)
- [ ] README documents the one-time tunnel token setup

### 3.3 Frontend (Vite + React, single page)  ·  done
- [x] `frontend/index.html` + Tailwind via CDN
- [x] `frontend/src/main.tsx` — React app with three panels (borrower list / live transcript / prompt history) + chat input
- [x] Polling `GET /conversations/{id}` every 3 s
- [x] Rollback button → `POST /prompts/rollback`

**Exit criterion**: Full 3-stage pipeline runs end-to-end with a real Vapi call to your phone. Recording saved. Frontend shows live transcript across all three stages.

**Status**: Phase 3 complete. 20 backend tests passing.

---

## Phase 4 — Learning loop  ·  done

### 4.1 Stats first (load-bearing)
- [x] `tests/test_stats.py` written *before* implementation (19 tests), validates against `scipy.stats.ttest_ind(equal_var=False)`
- [x] `backend/learning/stats.py` — Welch's t-test, Cohen's d, bootstrap percentile CI

### 4.2 Personas + simulator
- [x] `backend/learning/personas.py` — fixed seed, weighted persona picker
- [x] `backend/learning/simulator.py` — borrower↔agent conversation generator

### 4.3 Evaluator
- [x] `backend/learning/evaluator.py` — rubric scoring (per dimension + weighted total), per-persona breakdown

### 4.4 Compliance checker
- [x] `backend/compliance/checker.py` — 8 rules (regex + LLM judge), shared `_HARDSHIP_PAT` so detection and "fired" tracker stay aligned
- [x] `tests/test_compliance.py` — 20 tests pass, 3 LLM judge tests skipped by default

### 4.5 Prompt store + adoption gate
- [x] `backend/learning/prompt_store.py` — save, load latest, list versions, rollback, get_adopted
- [x] `backend/learning/loop.py` — full cycle: deterministic persona mix, paired index-i comparison, stat gate, compliance gate, real `score_std`, scores_by_persona return
- [x] Gate logic: p < 0.05 ∧ d ≥ 0.2 ∧ all 8 rules pass ∧ no compliance regression

### 4.6 Reproducibility
- [x] `scripts/run_learning_loop.py` — `--seed`, `--cycles`, `--agents`, `--resume`, `--dry-run`, `--meta-every`
- [x] Per-conversation scores exported to `data/scores/{agent}_scores.csv` with `cycle,index,score,condition`
- [x] Prompt versions exported to `data/prompts/{agent}_v{n}.json`

**Exit criterion**: dry-run cycle completes for all 3 agents, scores written, prompts versioned, meta-evaluator hooked. **DONE.**

---

## Phase 5 — DGM + reports + writeup  ·  in progress

### 5.1 Meta-evaluator  ·  done
- [x] `backend/learning/meta_evaluator.py` — 4 detectors (score-outcome decoupling, persona blindspot, zero-firing rules, judge κ) + `measure_judge_kappa`
- [x] `tests/test_meta_evaluator.py` — 16 tests pass (no LLM calls)
- [x] Meta-thresholds parametrised (`r_threshold`, `gap_threshold`, `kappa_threshold`); knobs are themselves versionable
- [x] Hooked into `scripts/run_learning_loop.py` (every N global cycles, default 3); findings persist to `meta_findings` and `data/meta/findings.jsonl`

### 5.2 Real / validation DGM run
- [ ] Run loop until at least one real meta-finding emerges, OR
- [x] If none emerge, ship a clearly-labelled validation test (planted flaw → caught) with explicit framing

### 5.3 Evolution report
- [x] `EVOLUTION_REPORT.md` auto-generated from raw data: per-conversation scores, prompt diffs across versions, statistical evidence, regressions, meta-findings
- [ ] Cost breakdown from `cf_calls` log

### 5.4 Docker / runbook  ·  SKIPPED per user
- [~] Docker compose deliverable removed from scope.
- [x] README documents the local-run sequence: `temporal server start-dev`, `uv run python -m backend.temporal_app.worker`, `uv run uvicorn backend.main:app --reload`, `cd frontend && bun dev`.

### 5.5 Submission artefacts
- [ ] `README.md` — architecture, handoff design, learning approach, meta-eval, compliance, limitations
- [ ] `DECISION_JOURNAL.md` — **handwritten by user**, not generated
- [ ] Audio recording of an Agent 2 call
- [ ] 2–3 minute demo video
- [ ] Public GitHub repo

**Exit criterion**: Single command runs the full system in < 5 min on a fresh machine (modulo cloudflared step). Evolution report numbers reproducible within tolerance.

---

## Cross-cutting (running tasks)

- [ ] Update `AGENTS.md` §11 phase table whenever a phase completes
- [ ] Log every CF call (enforced in `cf_client.py`)
- [ ] Surface limitations honestly in writeup
- [ ] Run `pytest -q` before declaring any phase complete
- [ ] Verify reproducibility: re-run `scripts/run_learning_loop.py --seed 42` after each major change

---

## Open decisions / risks (revisit as needed)

- [ ] Cloudflared token: documented in README, but verify it works on a fresh machine before submission
- [ ] CF model availability: smoke-test all aliases at startup; if any rotated, update `cf_client.MODELS`
- [ ] Voice TTFT: if 8b on free tier feels too slow during demo, document Vapi-native fallback (paid)
- [ ] Multi-day learning loop: confirm `--resume` works across day boundaries
- [ ] Defending the push/pull interpretation of the 500-token cap in interview
