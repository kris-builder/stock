CREATE TABLE IF NOT EXISTS ml_model_run (
    id TEXT PRIMARY KEY NOT NULL,
    name TEXT NOT NULL,
    model_type TEXT NOT NULL CHECK (model_type IN ('ridge', 'lightgbm')),
    status TEXT NOT NULL,
    strategy_id TEXT,
    version_id TEXT,
    universe_json TEXT NOT NULL,
    benchmark_symbol TEXT NOT NULL,
    start_date TEXT NOT NULL,
    end_date TEXT NOT NULL,
    config_json TEXT NOT NULL,
    diagnostics_json TEXT NOT NULL,
    oos_summary_json TEXT NOT NULL,
    equity_curve_json TEXT NOT NULL,
    refit_audit_json TEXT NOT NULL,
    gate_json TEXT,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_ml_model_run_created_at ON ml_model_run (created_at);
