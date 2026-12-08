CREATE TYPE IF NOT EXISTS daily_bar_values AS STRUCT (
    open DECIMAL(20, 8),
    high DECIMAL(20, 8),
    low DECIMAL(20, 8),
    close DECIMAL(20, 8),
    volume BIGINT,
    amount DECIMAL(24, 4),
    pct_chg DECIMAL(20, 8),
    upper_limit DECIMAL(20, 8),
    lower_limit DECIMAL(20, 8),
    is_suspended BOOLEAN
);

CREATE TABLE IF NOT EXISTS market_bars_daily (
    market VARCHAR NOT NULL,
    symbol VARCHAR NOT NULL,
    trade_date DATE NOT NULL,
    qfq daily_bar_values NOT NULL,
    raw daily_bar_values NOT NULL,
    source VARCHAR NOT NULL,
    PRIMARY KEY (market, symbol, trade_date)
);

CREATE TABLE IF NOT EXISTS trading_calendar (
    market VARCHAR NOT NULL,
    trade_date DATE NOT NULL,
    PRIMARY KEY (market, trade_date)
);

-- This snapshot commits with the bars, so a crash before SQLite finalization
-- can still replay the original inserted/updated counts.
CREATE TABLE IF NOT EXISTS market_sync_snapshot (
    receipt_id VARCHAR PRIMARY KEY,
    response_json VARCHAR NOT NULL
);
