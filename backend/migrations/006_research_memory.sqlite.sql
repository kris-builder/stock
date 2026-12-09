BEGIN IMMEDIATE;

CREATE TABLE IF NOT EXISTS research_memory (
    id TEXT PRIMARY KEY NOT NULL,
    run_id TEXT NOT NULL UNIQUE REFERENCES research_run (id),
    strategy_id TEXT REFERENCES strategy (id),
    version_id TEXT REFERENCES strategy_version (id),
    hypothesis TEXT NOT NULL,
    reason TEXT NOT NULL,
    concise_observation TEXT NOT NULL,
    concise_knowledge TEXT NOT NULL,
    metrics_vector_json TEXT NOT NULL,
    score REAL,
    is_sota INTEGER NOT NULL DEFAULT 0 CHECK (is_sota IN (0, 1)),
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS research_memory_sota_created ON research_memory (is_sota, created_at);
CREATE INDEX IF NOT EXISTS research_memory_created ON research_memory (created_at DESC);

COMMIT;
