CREATE TABLE IF NOT EXISTS operation_receipt (
    actor_scope TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    request_hash TEXT NOT NULL,
    request_id TEXT NOT NULL,
    receipt_id TEXT NOT NULL UNIQUE,
    response_json TEXT,
    created_at TEXT NOT NULL,
    PRIMARY KEY (actor_scope, idempotency_key)
);
