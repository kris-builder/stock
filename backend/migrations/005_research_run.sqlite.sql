BEGIN IMMEDIATE;

CREATE TABLE IF NOT EXISTS research_run (
    id TEXT PRIMARY KEY NOT NULL,
    prompt TEXT NOT NULL,
    universe_json TEXT NOT NULL,
    model_profile TEXT,
    max_iterations INTEGER NOT NULL CHECK (max_iterations BETWEEN 1 AND 3),
    status TEXT NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING', 'RUNNING', 'COMPLETED', 'FAILED')),
    prompt_tokens INTEGER NOT NULL DEFAULT 0 CHECK (prompt_tokens >= 0),
    completion_tokens INTEGER NOT NULL DEFAULT 0 CHECK (completion_tokens >= 0),
    total_tokens INTEGER NOT NULL DEFAULT 0 CHECK (total_tokens >= 0),
    estimated_cost_usd TEXT NOT NULL DEFAULT '0',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS research_run_created ON research_run (created_at);

CREATE TABLE IF NOT EXISTS research_event (
    sequence INTEGER PRIMARY KEY,
    id TEXT NOT NULL UNIQUE,
    run_id TEXT NOT NULL REFERENCES research_run (id),
    event_type TEXT NOT NULL CHECK (event_type IN (
        'node_started', 'tool_called', 'sandbox_result', 'backtest_completed',
        'reflection_triggered', 'run_completed', 'run_failed'
    )),
    data_json TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS research_event_run_sequence ON research_event (run_id, sequence);

COMMIT;
