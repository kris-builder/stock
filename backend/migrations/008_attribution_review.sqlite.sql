BEGIN IMMEDIATE;

CREATE TABLE IF NOT EXISTS attribution_review (
    id TEXT PRIMARY KEY NOT NULL,
    portfolio_id TEXT NOT NULL REFERENCES paper_portfolio (id),
    trade_date TEXT NOT NULL,
    headline TEXT NOT NULL,
    summary TEXT NOT NULL,
    top_contributors_json TEXT NOT NULL,
    top_detractors_json TEXT NOT NULL,
    commission_total TEXT NOT NULL,
    slippage_total TEXT NOT NULL,
    overlay_applied INTEGER NOT NULL CHECK (overlay_applied IN (0, 1)),
    suggested_prompts_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (portfolio_id, trade_date)
);

CREATE INDEX IF NOT EXISTS paper_settlement_receipt_by_day ON operation_receipt (
    json_extract(response_json, '$.portfolio_id'), json_extract(response_json, '$.as_of_date')
) WHERE actor_scope = 'paper.run-eod';

COMMIT;
