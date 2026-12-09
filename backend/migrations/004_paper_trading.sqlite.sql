BEGIN IMMEDIATE;

CREATE TABLE IF NOT EXISTS paper_position (
    portfolio_id TEXT NOT NULL REFERENCES paper_portfolio (id),
    symbol TEXT NOT NULL,
    available_qty INTEGER NOT NULL CHECK (available_qty >= 0),
    frozen_qty INTEGER NOT NULL CHECK (frozen_qty >= 0),
    cost_basis TEXT NOT NULL,
    last_price TEXT NOT NULL,
    PRIMARY KEY (portfolio_id, symbol),
    CHECK (available_qty + frozen_qty > 0)
);

CREATE TABLE IF NOT EXISTS paper_order (
    id TEXT PRIMARY KEY NOT NULL,
    portfolio_id TEXT NOT NULL REFERENCES paper_portfolio (id),
    trade_date TEXT NOT NULL,
    sequence_no INTEGER NOT NULL,
    symbol TEXT NOT NULL,
    side TEXT NOT NULL CHECK (side IN ('BUY', 'SELL')),
    requested_qty INTEGER NOT NULL CHECK (requested_qty > 0),
    status TEXT NOT NULL CHECK (status IN ('FILLED', 'REJECTED')),
    reject_reason TEXT,
    UNIQUE (portfolio_id, trade_date, sequence_no)
);

CREATE TABLE IF NOT EXISTS paper_fill (
    id TEXT PRIMARY KEY NOT NULL,
    order_id TEXT NOT NULL UNIQUE REFERENCES paper_order (id),
    filled_qty INTEGER NOT NULL CHECK (filled_qty > 0),
    price TEXT NOT NULL,
    commission TEXT NOT NULL,
    slippage TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS paper_nav_snapshot (
    portfolio_id TEXT NOT NULL REFERENCES paper_portfolio (id),
    trade_date TEXT NOT NULL,
    cash TEXT NOT NULL,
    market_value TEXT NOT NULL,
    total_equity TEXT NOT NULL,
    drawdown TEXT NOT NULL,
    benchmark_equity TEXT NOT NULL,
    peak_equity TEXT NOT NULL,
    max_drawdown TEXT NOT NULL,
    benchmark_base_close TEXT NOT NULL,
    PRIMARY KEY (portfolio_id, trade_date)
);

COMMIT;
