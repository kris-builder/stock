ALTER TABLE memory_document
    ADD COLUMN valid_at TIMESTAMPTZ,
    ADD COLUMN invalid_at TIMESTAMPTZ;

UPDATE memory_document SET valid_at = COALESCE(created_at, clock_timestamp());

ALTER TABLE memory_document
    ALTER COLUMN valid_at SET NOT NULL,
    ALTER COLUMN valid_at SET DEFAULT clock_timestamp();

DROP INDEX IF EXISTS memory_confirmed_profile_idx;
CREATE UNIQUE INDEX memory_confirmed_profile_idx ON memory_document (owner_id)
    WHERE kind = 'profile' AND status = 'confirmed' AND invalid_at IS NULL;
CREATE INDEX memory_document_active_idx ON memory_document (owner_id, kind, valid_at DESC)
    WHERE invalid_at IS NULL;
