BEGIN IMMEDIATE;

CREATE TABLE IF NOT EXISTS evidence_record (
    id TEXT PRIMARY KEY NOT NULL,
    source TEXT NOT NULL,
    title TEXT NOT NULL,
    summary TEXT NOT NULL,
    published_at TEXT NOT NULL,
    symbols_json TEXT NOT NULL,
    url TEXT,
    content_hash TEXT NOT NULL UNIQUE
);

CREATE INDEX IF NOT EXISTS evidence_record_published ON evidence_record (published_at);

CREATE TABLE IF NOT EXISTS risk_debate (
    id TEXT PRIMARY KEY NOT NULL,
    idempotency_key TEXT NOT NULL UNIQUE,
    request_hash TEXT NOT NULL,
    as_of_date TEXT NOT NULL,
    symbols_json TEXT NOT NULL,
    evidence_ids_json TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING', 'RUNNING', 'COMPLETED', 'FAILED')),
    prompt_tokens INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0,
    total_tokens INTEGER NOT NULL DEFAULT 0,
    estimated_cost_usd TEXT NOT NULL DEFAULT '0',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS risk_debate_as_of_date ON risk_debate (as_of_date);

CREATE TABLE IF NOT EXISTS risk_debate_event (
    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
    id TEXT NOT NULL UNIQUE,
    debate_id TEXT NOT NULL REFERENCES risk_debate (id),
    event_type TEXT NOT NULL,
    data_json TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS risk_debate_event_replay ON risk_debate_event (debate_id, sequence);

CREATE TABLE IF NOT EXISTS risk_overlay (
    id TEXT PRIMARY KEY NOT NULL,
    debate_id TEXT NOT NULL UNIQUE REFERENCES risk_debate (id),
    as_of_date TEXT NOT NULL,
    exposure_scale TEXT NOT NULL,
    symbol_caps_json TEXT NOT NULL,
    rationale TEXT NOT NULL,
    evidence_ids_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL CHECK (expires_at > created_at)
);

CREATE INDEX IF NOT EXISTS risk_overlay_expires ON risk_overlay (expires_at);
CREATE INDEX IF NOT EXISTS risk_overlay_created ON risk_overlay (created_at DESC, id DESC);

COMMIT;
