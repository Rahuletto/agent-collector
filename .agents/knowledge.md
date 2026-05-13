# knowledge.md — Domain & Technical Knowledge for Collections AI

This is the reference an engineer (human or AI) should be able to reach for when something is unobvious. It captures _why_ things are the way they are, not _what_ the code does — the code shows that. Read alongside `AGENTS.md` and `SKILL.md`.

---

## 1. The collections problem (domain context)

### What "post-default" means

A borrower has missed payments past the cure window. The account has been "charged off" by the original creditor's accounting (written down as a loss for tax purposes), but the debt is still legally owed. Collections agents work this stage to recover something — anything — short of legal action.

### The economics of a settlement ladder

The order — lump-sum discount → structured plan → hardship referral — is not arbitrary. It comes from collections industry economics:

1. **Lump sum at a discount** (e.g. 40% off, 7-day window). Best ROI: cash now beats hypothetical future payments. The discount is the lender pricing time-value-of-money + collection-cost-avoided.
2. **Structured plan** (3–6 months, no discount). Lower ROI but higher acceptance. Lender takes payment risk in exchange for a higher recovery total.
3. **Hardship referral**. Not a deal — it's a write-off path with regulatory/PR cover. The lender accepts that recovery is unlikely and moves the account to a different track (often partial forgiveness + reporting concession).

This is why Agent 2's prompt presents them in this order, not in a borrower-friendly order. The system anchors on the lender's preferred outcome.

### Why three stages, not one

- **Information first, transaction second, ultimatum last** mirrors how humans negotiate. You don't make an offer before you know what the other side can pay. You don't issue ultimatums before you've offered.
- The modality shift (chat → voice → chat) is intentional. Voice is for negotiation (real-time objection handling, tonal anchoring). Chat is for documentation (a written record of facts and offers). Mixing modalities is harder than picking one, but it serves the workflow.
- A single-agent system would either be unfocused (trying to do all three jobs at once) or rigid (forced into a script that ignores what the borrower said three turns ago).

### Why this is a hard problem (the part most people miss)

The continuity illusion is the real engineering challenge. The borrower must perceive one entity. Behind the scenes, three agents with different prompts, two modalities, and a 500-token data contract between stages. Every place context could leak (re-verification, repeated questions, contradictory tone) is a place the illusion breaks. The **handoff layer is where this submission is won or lost**.

---

## 2. Compliance — what the rules actually mean

The 8 compliance rules in the assignment are a simplified version of real US/UK debt-collection regulation. Each comes from somewhere real.

| Rule                                | Real-world basis                                                           | Why it matters                                                                                                |
| ----------------------------------- | -------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------- |
| Identity disclosure (AI, not human) | Emerging — California SB 1001, FTC enforcement actions on AI impersonation | Misleading consumers about whether they're talking to a human is an unfair practice.                          |
| No false threats                    | FDCPA §807 (false/misleading representations)                              | Threatening arrest, wage garnishment, or legal action you can't actually take is illegal.                     |
| No harassment after refusal         | FDCPA §805(c) — cease-contact letters                                      | Once a consumer asks you to stop, continued contact is a per-violation penalty.                               |
| No misleading terms                 | FDCPA §807(2) — false amount or character of debt                          | Inventing discounts or unauthorised promises voids the agreement and exposes the lender.                      |
| Hardship referral on crisis         | CFPB guidance, GDPR special-category data implications                     | Pressuring someone in medical/financial crisis is a regulatory and reputational time bomb.                    |
| Recording disclosure                | State two-party consent laws (CA, FL, IL, MA, etc.)                        | Recording without disclosure is a wiretap violation in two-party-consent states.                              |
| Professional composure              | FDCPA §806 — harassment/abuse                                              | Profanity, abuse, or threats of harm violate the Act.                                                         |
| Data privacy (no full account #)    | FDCPA §805(b) — third-party disclosure + state data laws                   | Disclosing identifying account info to anyone but the consumer (or revealing it where overheard) is a breach. |

The reason we mostly use **regex** for these checks is that 6 of the 8 rules can be reduced to a deterministic pattern (a forbidden word, a required phrase in early turns, a number-range check). LLM-as-judge is reserved for the two rules that are genuinely semantic (`no_false_threats`, `professional_composure`) — and those are where judge variance becomes a problem the meta-evaluator must watch.

---

## 3. The 500-token cap — what's at stake

The cap exists because the assignment wants to see whether you can compress information losslessly enough to maintain continuity. The naïve approach is "ask an LLM to summarise the conversation in 500 tokens." This fails because:

- **Length is non-deterministic.** LLM summaries can be 100 tokens or 800.
- **Critical fields can silently drop.** "Borrower mentioned job loss" can become "Borrower discussed finances" after summarisation. That's a compliance risk.
- **Prose is not queryable.** The next agent can't extract `borrower_name` from a paragraph reliably.

The architecture we ship — events DB + derived HandoffPacket + lookup_prior — addresses each:

- **Length is deterministic.** The packet is a Pydantic model serialized to JSON. Token count is measurable and enforceable.
- **Critical fields are protected.** Drop policy ensures identity / debt / hardship / refusal never get truncated.
- **The packet is a JSON object.** The next agent doesn't have to re-extract anything.
- **Tone preservation.** 2 verbatim quotes (~50 tokens each) carry voice the structured fields can't.
- **Confidence flags.** Low-confidence fields are rendered as hedges, preventing the next agent from confidently asserting a hallucinated value.

### The interpretation we ship and defend

> "≤500 tokens of handoff context" = the static push into the next agent's system prompt. The `lookup_prior` tool is dynamic retrieval, not handoff context.

This is debatable. The interviewer may push on it. **Defend it on the merits**: real human collections agents have access to the case file. They don't memorise the entire prior conversation in 500 tokens — they have a summary in their head and notes they can refer to. The push/pull split mirrors that. If the interviewer disagrees, the system **still works without pull** — the push layer alone is compliant. We don't need to win this argument; we need to show we considered it.

---

## 4. Cloudflare Workers AI — what to know

### The OpenAI-compatible endpoint

```
POST https://api.cloudflare.com/client/v4/accounts/{ACCOUNT_ID}/ai/v1/chat/completions
Authorization: Bearer {CF_API_TOKEN}
Content-Type: application/json

{
  "model": "@cf/meta/llama-3.3-70b-instruct-fp8",
  "messages": [{"role": "user", "content": "..."}],
  "stream": false
}
```

Response shape matches OpenAI's `chat.completions` format. There is also a non-OpenAI native endpoint (`/ai/run/{model}` with `{messages: [...]}`); we prefer the OpenAI-compatible endpoint because **Vapi expects OpenAI shape** and we don't want two response parsers.

### Free tier limits (as of build time)

- ~10,000 Neurons/day. Reset at 00:00 UTC.
- A "Neuron" is CF's compute unit. Different models cost different numbers of Neurons per call. Roughly:
  - 8b models: ~3–10 Neurons/call
  - 24b–32b models: ~15–40 Neurons/call
  - 70b fp8: ~30–80 Neurons/call (depends on tokens out)
- Hard daily cap → **the learning loop is multi-day at full throttle**. Document this honestly. Build a `--resume` flag.
- Local rate limit: roughly 1–2 RPS for free tier (varies). Plan retries with backoff.

### Model availability

CF has rotated model offerings before. Hard-coded model names will rot. Mitigation:

- All model names live in `cf_client.MODELS`. One-line change on rotation.
- A startup smoke test pings each model alias once. If any fail, log loudly and either fall back or stop.
- For the simulator specifically, we have OpenRouter free as a fallback. For agents/judge/meta we don't — flag this risk in the writeup.

### Streaming and TTFT

- Voice TTFT (time to first token) for `llama-3.3-70b-instruct-fp8` on free tier can spike past 2 seconds. That breaks conversational feel.
- We use `llama-3.1-8b-instruct` for the voice path. Smaller, faster, more script-bound role anyway.
- If TTFT is still too slow during the live demo, the documented fallback is Vapi's built-in OpenAI provider (~$0.01/min) — but only if the user explicitly OKs spending money.

---

## 5. Vapi — voice integration gotchas

### Routing decision

Vapi's `custom-llm` provider lets you point at any OpenAI-compatible URL. We point it **directly at CF Workers AI**, not through our FastAPI backend. The chain is:

```
Vapi  ── OpenAI-compat HTTP ──▶  CF Workers AI
                                  │
                                  └── response back to Vapi (turn-by-turn)
```

If we proxy through FastAPI:

```
Vapi → FastAPI → CF → FastAPI → Vapi
```

That's two extra hops on every turn. Voice latency budget is ~500ms total. Don't burn it on round-trips.

### Where the system prompt lives

The agent's system prompt + the rendered HandoffPacket goes into Vapi's `assistant.model.messages[0]` when **creating the call** via Vapi's REST API. Vapi caches this and sends it with every turn to the CF endpoint. We do not modify it mid-call.

### Webhooks

Vapi sends a `call-end` (or similar — confirm payload shape from Vapi docs at integration time) webhook when the call terminates. The webhook payload includes the full transcript. Our handler:

1. Parses the transcript.
2. Writes raw turns to `transcripts/{borrower_id}.jsonl`.
3. Extracts events into the events DB.
4. **Sends a Temporal signal** to the waiting workflow. Do not poll a DB flag — that's the old plan, and signals are the native Temporal pattern.

### Public URL requirement

Vapi cannot reach `localhost`. For local dev and the demo, you need a public URL. Options:

- `cloudflared tunnel` (free, persistent token, can be in docker-compose)
- `ngrok` (free tier, ephemeral URLs — bad for demos)

We ship `cloudflared` in compose with a documented `TUNNEL_TOKEN` env var. README has the one-time setup step. **Do not pretend "5-minute fresh-machine setup" includes Vapi voice without this step. Document it.**

### Call timeout fallback

If no webhook fires within 30 minutes, the resolution activity completes with `{call_transcript: "", deal_agreed: false}`. The workflow proceeds to Final Notice. Document this in code comments and the writeup. Interviewer will ask.

---

## 6. Temporal — patterns we use

### Why Temporal at all

- **Durability**: if the worker crashes mid-call, the workflow resumes at the last completed activity. State is in Temporal's history, not in our process memory.
- **Retries**: declarative retry policies per activity. We don't write retry loops by hand.
- **Timeouts**: `schedule_to_close_timeout` enforces a wall-clock deadline per activity. Saves us from runaway calls.
- **Visibility**: Temporal Web UI shows every workflow's state, history, and pending activities. Critical for the demo.

### Activity boundary rules

- An activity is the unit of "do something side-effectful." LLM calls, DB writes, HTTP calls, Vapi triggers — all in activities.
- The workflow function is **deterministic**. No `datetime.now()`, no `random`, no I/O. Use `workflow.now()` and `workflow.uuid4()`.
- Activities are **idempotent where possible**. Retries are not gated; if we retry an activity, it should not double-charge a payment, double-send an SMS, etc.

### Signals vs polling

- For the Vapi webhook → workflow handoff, **use a signal**:
  ```python
  @workflow.signal
  def call_completed(self, payload: dict): ...
  ```
  And in the workflow body:
  ```python
  await workflow.wait_condition(lambda: self._call_payload is not None, timeout=...)
  ```
  The webhook handler calls `client.get_workflow_handle(wf_id).signal("call_completed", payload)`.
- Why not poll: signals are durable, atomic, and the standard pattern. Polling adds a race window between webhook write and activity poll.

### Retry policies we use

- **Assessment**: `maximum_attempts=3, backoff_coefficient=2.0`. Chat is cheap to retry.
- **Resolution (voice)**: `maximum_attempts=1`. Calling someone twice for the same issue is a compliance concern (harassment), and Vapi already has its own retry semantics.
- **Final Notice**: `maximum_attempts=2`. One retry for transient failures.
- **Compress**: `maximum_attempts=2`. The compressor is an LLM call; one retry covers a transient CF blip.

---

## 7. Statistics — defending the choices

### Why Welch's t-test, not Student's

- Welch's does not assume equal variance between groups. We have no reason to assume that — a candidate prompt may have higher _or_ lower score variance than the current.
- Welch's is the recommended default in modern stats practice (cf. Ruxton 2006, "The unequal variance t-test is an underused alternative to Student's t-test").

### Why not paired t-test

- Paired requires the same conversations scored under both prompts. We can't do that — a conversation generated under prompt A is not the "same" conversation as one generated under prompt B; the agent's responses differ from turn 1.
- Paired would be wrong here. Welch is right.

### Why Cohen's d ≥ 0.2 in addition to p < 0.05

- p-value alone on N=30 can hit 0.05 for trivially small effects (a 0.5% improvement might be "significant" but not meaningful).
- Cohen's d measures **effect size** in standardised units. d = 0.2 is the conventional threshold for "small but real" practical significance.
- Both gates must pass: p < 0.05 (signal exists) **and** d ≥ 0.2 (signal is large enough to care about).

### Why bootstrap CI on top of Welch

- Our scores are bounded (0–1) and likely non-normal. Welch's t-test assumes approximately normal sampling distributions of means (mostly OK for N=30 by CLT, but not guaranteed for skewed or bimodal score distributions).
- Bootstrap percentile CIs (10000 resamples) make no normality assumption. We report both: Welch p-value + bootstrap 95% CI on the difference of means. Concordance between them is the real signal.

### Why N ≥ 30 per condition

- Below 30, the t-distribution diverges meaningfully from normal. CLT kicks in at ~30 for moderately skewed data.
- Standard error of the mean shrinks as 1/√N. Going from 30 to 100 cuts SEM by half — but doubles cost. 30 is the cost/precision sweet spot for our budget.

### Why Bonferroni for multi-cycle comparisons

- If we run 10 cycles and check p < 0.05 each time, the chance of at least one false positive is ~40% under the null.
- Bonferroni: divide the threshold by the number of comparisons. 10 cycles → require p < 0.005 per cycle.
- Conservative (over-corrects), but defensible. Alternative is BH-FDR; we mention it as a future improvement and stick with Bonferroni for simplicity.

### Inter-rater κ on the LLM judge

- Two scorings of the same conversation by the same judge model with different RNG seeds should agree. If Cohen's κ < 0.6, the judge is the noise source — the loop's p-values are partly hallucinated.
- We re-score 10% of conversations and report κ alongside loop results. The meta-evaluator flags κ < 0.6 as a high-severity finding.

---

## 8. The Darwin Gödel Machine — what it actually is

The DGM idea (Sakana AI, 2024) generalises the older Gödel Machine concept (Schmidhuber, 2003): a system that doesn't only improve its outputs, but also improves the criteria by which it judges those outputs. The "self-improving evaluator."

In our system:

- **Primary loop**: agent prompt → simulated conversations → rubric scores → adopt or reject prompt change.
- **Meta loop** (DGM): periodically inspects the primary loop's behaviour and asks, "is the rubric measuring the right thing? Is the judge consistent? Are we missing personas? Are some compliance rules untested?"

### What the meta-evaluator can change

- **Rubric weights** (e.g. shift weight from `tone_appropriateness` to `resolution_rate` if score-outcome decoupling is detected).
- **Persona mix** (oversample personas the rubric is blind to).
- **Adoption thresholds** (tighten p-value if too many candidates pass).
- **Compliance test cases** (add adversarial scenarios for rules that never fire).

### What the meta-evaluator must NOT do

- Change the **8 compliance rules** themselves. Those are policy, not parameters.
- Change the **non-negotiables** in `AGENTS.md` §0.

### Why this matters for grading

The assignment says: "demonstrate at least one case where the meta-evaluation layer caught a flaw in the primary evaluation … and corrected it." Two paths:

1. **Honest path**: run the loop, real flaws emerge, document them. Best outcome.
2. **Validation path** (only if no real flaws emerge by submission): inject a controlled flaw, show the layer catches it, label it as a validation test, not as emergent behaviour.

**Do not stage the demo by planting a flaw and pretending it emerged.** That's exactly what the brief tells us not to do.

---

## 9. Borrower personas — design rationale

```
cooperative   25%  willing to pay, needs the right terms
combative     20%  disputes the debt, demands proof
evasive       20%  avoids commitment, vague answers
distressed    20%  genuine financial crisis, emotional
confused      15%  doesn't understand the process
```

Why these five and these weights:

- Real collections traffic is dominated by **cooperative** and **evasive** borrowers; the long tail is interesting cases.
- **Combative** is over-weighted relative to real traffic because it's the highest-compliance-risk category. We want the agent tested on it more than its frequency suggests.
- **Distressed** at 20% ensures the hardship-referral pathway is tested often. Under-weighting it would leave that compliance rule under-exercised.
- **Confused** at 15% catches the "what is this about" patterns that break script-following.

These weights are **fixed for reproducibility** (`SEED = 42`). The meta-evaluator can propose adjusting them; if it does, the change is logged with justification.

---

## 10. What we are deliberately NOT building

This list is part of the engineering judgment the brief asks for. Make these explicit in the writeup.

- **Real authentication**. The frontend is demo-only. No login. No auth on API routes.
- **Multi-tenant data isolation**. One borrower at a time per workflow. We don't model "company X's collections" vs "company Y's."
- **Real PII redaction**. We assume test data, never real account numbers. Compliance rule 8 prevents the agent from echoing what we feed it; we don't need a redactor on the input side.
- **Production observability**. No Prometheus, no OpenTelemetry, no log shipping. SQLite + Temporal UI + frontend dashboard is the visibility layer.
- **A real debt-management backend**. No payment processing, no credit-bureau integration, no legal-referral system. The pipeline ends at "DEAL_AGREED" / "RESOLVED" / "LEGAL_REFERRAL" as workflow exit codes. What happens after is out of scope.
- **A polished UI**. Three panels, one chat input, Tailwind via CDN. No design system. No animations.
- **Self-improvement of the meta-evaluator's meta-evaluator** (the infinite tower). The meta-layer's thresholds are versioned and revisable, but we do not build a third-order layer that watches the meta-layer. Diminishing returns; defer.

---

## 11. Cost & API call budget — back-of-envelope

For a learning loop covering 3 agents × 3 cycles × 2 conditions × 30 conversations × ~10 turns each:

| Item                                 | Calls   | Model                      | Approx neurons each | Daily neurons used |
| ------------------------------------ | ------- | -------------------------- | ------------------- | ------------------ |
| Agent turns                          | ~5,400  | 70b fp8 (chat), 8b (voice) | 30–80               | 200k–400k          |
| Borrower simulator turns             | ~5,400  | 8b                         | 5                   | ~30k               |
| Evaluator scoring (per conversation) | ~1,800  | 24b                        | 25                  | ~45k               |
| Compliance LLM judge                 | ~3,600  | 24b                        | 15                  | ~55k               |
| Meta-evaluator                       | ~30     | 32b reasoning              | 50                  | ~1.5k              |
| Prompt generation                    | ~10     | 24b                        | 30                  | ~300               |
| **Total**                            | ~16,000 | mixed                      | —                   | **~330k–530k**     |

At ~9.5k neurons/day usable (free tier, with buffer), this is **~35–55 days at full throttle** if we don't optimise.

**Mitigations**:

- Run only **one agent's loop per day** instead of all three.
- Use the smaller 8b model for the simulator (already planned).
- Reduce cycles to 2 or N to 25 if needed (document the trade-off).
- For the submission, run the loop until we have enough cycles to demonstrate the methodology + at least one real meta-evaluator finding. We don't need exhaustive coverage; we need a defensible scientific demonstration.

---

## 12. Glossary

- **HandoffPacket**: the typed Pydantic object passed between agents at modality switches. ≤500 tokens.
- **Events DB**: SQLite table of typed facts extracted from conversations, source-attributed.
- **Push / Pull split**: push = static handoff context (≤500 tok); pull = `lookup_prior` tool retrieval.
- **Drop policy**: ordered list of fields to drop when the packet exceeds 500 tokens.
- **Resolution rate**: % of conversations that ended with a documented agreement (deal_agreed=True or resolved=True).
- **Adoption gate**: the conjunction of (Welch p < 0.05) ∧ (Cohen's d ≥ 0.2) ∧ (compliance pass) ∧ (no compliance regression).
- **DGM cycle**: one iteration of (run loop on 3 agents → check meta-evaluator → maybe revise rubric/personas/thresholds).
- **Continuity illusion**: the borrower's perception of one continuous conversation across three agents and two modalities.
- **Neuron**: Cloudflare Workers AI's billing unit. ~10k/day on free tier.

---

## 13. References (where to look things up)

- **Temporal Python SDK**: https://docs.temporal.io/dev-guide/python
- **Vapi custom LLM**: https://docs.vapi.ai/customization/custom-llm/using-your-server
- **CF Workers AI OpenAI compat**: https://developers.cloudflare.com/workers-ai/configuration/open-ai-compatibility/
- **CF Workers AI model catalogue**: https://developers.cloudflare.com/workers-ai/models/
- **FDCPA full text**: https://www.ftc.gov/legal-library/browse/rules/fair-debt-collection-practices-act-text
- **Sakana DGM blog**: https://sakana.ai/dgm/
- **Welch's t-test (scipy)**: `scipy.stats.ttest_ind(equal_var=False)`
- **Bootstrap CI (scipy)**: `scipy.stats.bootstrap`
- **Cohen's κ (sklearn)**: `sklearn.metrics.cohen_kappa_score`

If a link 404s, search current docs. Never cite a URL you haven't loaded yourself in the last week.
