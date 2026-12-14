
CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public;

CREATE TABLE watchlist_item (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    symbol TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    asset_type TEXT NOT NULL CHECK (asset_type IN ('stock', 'etf')),
    group_name TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX watchlist_item_updated_at_idx ON watchlist_item (updated_at);

CREATE TABLE market_bar_cache (
    symbol TEXT NOT NULL,
    trade_date DATE NOT NULL,
    adjust TEXT NOT NULL CHECK (adjust IN ('qfq', 'raw')),
    open NUMERIC(20, 6) NOT NULL,
    high NUMERIC(20, 6) NOT NULL,
    low NUMERIC(20, 6) NOT NULL,
    close NUMERIC(20, 6) NOT NULL,
    volume BIGINT,
    amount NUMERIC(20, 6),
    pct_chg NUMERIC(20, 6),
    PRIMARY KEY (symbol, trade_date, adjust)
);

CREATE TABLE market_bar_sync (
    symbol TEXT NOT NULL,
    adjust TEXT NOT NULL CHECK (adjust IN ('qfq', 'raw')),
    covered_days INTEGER NOT NULL CHECK (covered_days > 0),
    expires_at TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (symbol, adjust)
);

CREATE TABLE symbol_catalog (
    symbol TEXT PRIMARY KEY,
    code TEXT NOT NULL,
    name TEXT NOT NULL,
    asset_type TEXT NOT NULL CHECK (asset_type IN ('stock', 'etf')),
    exchange TEXT NOT NULL CHECK (exchange IN ('SH', 'SZ', 'BJ')),
    industry TEXT,
    initials TEXT NOT NULL,
    is_seed BOOLEAN NOT NULL DEFAULT false,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE financial_metric_snapshot (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    symbol TEXT NOT NULL,
    report_period DATE NOT NULL,
    revenue NUMERIC(20, 6),
    net_profit NUMERIC(20, 6),
    roe NUMERIC(20, 6),
    operating_cash_flow NUMERIC(20, 6),
    source_title TEXT NOT NULL,
    source_url TEXT NOT NULL,
    published_at TIMESTAMPTZ,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (symbol, report_period)
);

CREATE TABLE announcement_chunk (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    symbol TEXT NOT NULL,
    title TEXT NOT NULL,
    source_url TEXT NOT NULL,
    published_at TIMESTAMPTZ NOT NULL,
    content_markdown TEXT NOT NULL,
    embedding vector(1024),
    fts_tsv tsvector GENERATED ALWAYS AS (
        to_tsvector('simple'::regconfig, title || ' ' || content_markdown)
    ) STORED,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX announcement_chunk_symbol_published_idx ON announcement_chunk (symbol, published_at);
CREATE INDEX announcement_chunk_fts_idx ON announcement_chunk USING gin (fts_tsv);
CREATE INDEX announcement_chunk_embedding_idx ON announcement_chunk USING hnsw (embedding vector_cosine_ops);

CREATE TABLE operation_receipt (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    actor_scope TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    request_hash TEXT NOT NULL,
    response_body JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (actor_scope, idempotency_key)
);
