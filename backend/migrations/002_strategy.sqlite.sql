BEGIN IMMEDIATE;

CREATE TABLE IF NOT EXISTS strategy (
    id TEXT PRIMARY KEY NOT NULL,
    name TEXT NOT NULL,
    description TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'DRAFT',
    universe_json TEXT NOT NULL,
    benchmark_symbol TEXT NOT NULL,
    trials_count INTEGER NOT NULL DEFAULT 0 CHECK (trials_count >= 0),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS strategy_status ON strategy (status);

CREATE TABLE IF NOT EXISTS strategy_version (
    id TEXT PRIMARY KEY NOT NULL,
    strategy_id TEXT NOT NULL REFERENCES strategy (id),
    version_no INTEGER NOT NULL CHECK (version_no >= 1),
    code TEXT NOT NULL,
    params_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (strategy_id, version_no)
);

CREATE TABLE IF NOT EXISTS backtest_report (
    id TEXT PRIMARY KEY NOT NULL,
    strategy_version_id TEXT NOT NULL REFERENCES strategy_version (id),
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS backtest_report_version ON backtest_report (strategy_version_id);

COMMIT;
