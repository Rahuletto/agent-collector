-- SQLite schema for the collections AI system.
-- Source of truth for table layout. `connection.get_db()` runs this on first open.
-- Append-only spirit: prefer adding rows over mutating them. The events and
-- prompt_versions tables in particular are never updated in place.

PRAGMA foreign_keys = ON;
PRAGMA journal_mode = WAL;


-- One row per borrower. The pipeline runs one Temporal workflow per row here.
CREATE TABLE IF NOT EXISTS borrowers (
    id              TEXT PRIMARY KEY,
    name            TEXT NOT NULL,
    phone           TEXT,
    account_last4   TEXT NOT NULL,
    debt_amount     REAL NOT NULL,
    debt_age_days   INTEGER NOT NULL,
    stage           TEXT NOT NULL DEFAULT 'assessment',  -- assessment | resolution | final_notice | closed
    outcome         TEXT,                                 -- deal_agreed | resolved | legal_referral | null
    created_at      TEXT NOT NULL DEFAULT (datetime('now'))
);


-- One row per (borrower, agent) chat or voice session. Messages live in the
-- on-disk transcript JSONL; this row is the index plus the rendered handoff
-- packet that was used to seed the next agent.
CREATE TABLE IF NOT EXISTS conversations (
    id              TEXT PRIMARY KEY,
    borrower_id     TEXT NOT NULL REFERENCES borrowers(id),
    agent           TEXT NOT NULL,                        -- assessment | resolution | final_notice
    transcript_path TEXT NOT NULL,                        -- relative to TRANSCRIPTS_DIR
    handoff_packet  TEXT,                                 -- JSON of HandoffPacket (set at end of stage)
    score           REAL,                                 -- composite rubric score, set by evaluator
    created_at      TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_conversations_borrower ON conversations(borrower_id);


-- Typed facts extracted from conversations. The HandoffPacket is a derived
-- VIEW over this table; this is the source of truth for any fact about a
-- borrower. Append-only: if a fact changes, write a new row with newer ts.
-- source_msg_id points at a turn in the transcript jsonl for audit.
CREATE TABLE IF NOT EXISTS events (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    borrower_id     TEXT NOT NULL REFERENCES borrowers(id),
    field           TEXT NOT NULL,                        -- e.g. employment_status, hardship_flag, offer_made
    value           TEXT NOT NULL,                        -- stringified; consumers cast as needed
    confidence      TEXT NOT NULL CHECK (confidence IN ('high', 'medium', 'low')),
    source_msg_id   INTEGER,                              -- turn index in the jsonl, nullable for system events
    written_by      TEXT NOT NULL,                        -- assessment | resolution | final_notice | system
    ts              TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_events_borrower_field ON events(borrower_id, field, ts DESC);


-- Versioned prompts. Every candidate (adopted or rejected) is persisted with
-- the statistical evidence that led to the decision.
CREATE TABLE IF NOT EXISTS prompt_versions (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    agent              TEXT NOT NULL,                     -- assessment | resolution | final_notice
    version            INTEGER NOT NULL,                  -- monotonic per agent
    prompt_text        TEXT NOT NULL,
    parent_version     INTEGER,                           -- the version this was diffed from
    score_mean         REAL,
    score_std          REAL,
    p_value            REAL,
    cohens_d           REAL,
    n_samples          INTEGER,
    adopted            INTEGER NOT NULL DEFAULT 0,        -- 1 | 0
    compliance_passed  INTEGER NOT NULL DEFAULT 0,        -- 1 | 0
    reject_reason      TEXT,
    created_at         TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (agent, version)
);
CREATE INDEX IF NOT EXISTS idx_prompt_versions_agent ON prompt_versions(agent, version DESC);


-- Versioned rubric weights. The meta-evaluator may propose changes; humans /
-- the loop driver apply them. Every change keeps a row here for audit.
CREATE TABLE IF NOT EXISTS rubric_versions (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    weights      TEXT NOT NULL,                           -- JSON {metric: weight}
    proposed_by  TEXT NOT NULL,                           -- meta_evaluator | manual
    reason       TEXT,
    active       INTEGER NOT NULL DEFAULT 0,              -- 1 = current
    created_at   TEXT NOT NULL DEFAULT (datetime('now'))
);


-- Findings emitted by the meta-evaluator. One row per detection.
CREATE TABLE IF NOT EXISTS meta_findings (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    flaw          TEXT NOT NULL,
    evidence      TEXT NOT NULL,
    proposed_fix  TEXT NOT NULL,
    severity      TEXT NOT NULL CHECK (severity IN ('low', 'medium', 'high')),
    applied       INTEGER NOT NULL DEFAULT 0,             -- 1 if a follow-up action ran
    applied_note  TEXT,
    created_at    TEXT NOT NULL DEFAULT (datetime('now'))
);


-- Every Cloudflare Workers AI call is logged. The cost report and evolution
-- report are generated from this table.
CREATE TABLE IF NOT EXISTS cf_calls (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    model        TEXT NOT NULL,                           -- the resolved CF model id, not the alias
    alias        TEXT NOT NULL,                           -- the alias from cf_client.MODELS
    purpose      TEXT NOT NULL,                           -- free-form: 'assessment_turn', 'evaluator_score', etc.
    latency_ms   INTEGER NOT NULL,
    prompt_chars INTEGER,                                 -- rough proxy for input size
    output_chars INTEGER,                                 -- rough proxy for output size
    ok           INTEGER NOT NULL DEFAULT 1,              -- 0 if the call failed
    error        TEXT,
    ts           TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_cf_calls_ts ON cf_calls(ts);
