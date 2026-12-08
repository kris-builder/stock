BEGIN IMMEDIATE;

CREATE TABLE IF NOT EXISTS strategy_gate_attempt (
    strategy_id TEXT PRIMARY KEY NOT NULL REFERENCES strategy (id),
    trials_count INTEGER NOT NULL CHECK (trials_count > 0)
);

CREATE TABLE IF NOT EXISTS paper_portfolio (
    id TEXT PRIMARY KEY NOT NULL,
    strategy_id TEXT NOT NULL REFERENCES strategy (id),
    active_strategy_version_id TEXT NOT NULL UNIQUE REFERENCES strategy_version (id),
    initial_cash TEXT NOT NULL,
    cash TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS paper_portfolio_strategy ON paper_portfolio (strategy_id);

COMMIT;
