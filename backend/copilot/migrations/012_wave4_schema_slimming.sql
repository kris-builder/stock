-- Wave 4 Schema Slimming Migration
-- Section 1: Memory 2+1 (profile/core/episode) + kv_cache + drop retired memory tables

CREATE TABLE IF NOT EXISTS kv_cache (
    key TEXT PRIMARY KEY,
    value_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    expires_at TIMESTAMPTZ,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);

CREATE INDEX IF NOT EXISTS kv_cache_expires_idx
    ON kv_cache (expires_at)
    WHERE expires_at IS NOT NULL;

DO $$
BEGIN
    IF to_regclass(format('%I.memory_consolidation_cursor', current_schema())) IS NOT NULL THEN
        INSERT INTO kv_cache (key, value_json, updated_at)
        SELECT
            'dreaming:cursor:' || conversation_id,
            jsonb_build_object(
                'conversation_id', conversation_id,
                'last_processed_seq', last_processed_seq,
                'cursor_version', cursor_version,
                'handoff_draft_json', handoff_draft_json,
                'last_run_status', last_run_status,
                'last_error', last_error,
                'consecutive_failures', consecutive_failures
            ),
            updated_at
        FROM memory_consolidation_cursor
        ON CONFLICT (key) DO NOTHING;
    END IF;
    EXECUTE format('DROP TABLE IF EXISTS %I.memory_revision CASCADE', current_schema());
    EXECUTE format('DROP TABLE IF EXISTS %I.epoch_memory_snapshot CASCADE', current_schema());
    EXECUTE format('DROP TABLE IF EXISTS %I.memory_consolidation_cursor CASCADE', current_schema());
END $$;

-- Break self-referential FK (base_memory_id -> memory_document.id) before deleting inactive rows.
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = current_schema()
          AND table_name = 'memory_document'
          AND column_name = 'base_memory_id'
    ) THEN
        UPDATE memory_document
        SET base_memory_id = NULL, base_version = NULL
        WHERE base_memory_id IS NOT NULL;
    END IF;
END $$;

-- Clean up inactive legacy rows before migrating kind/status.
DELETE FROM memory_document
WHERE status IN ('rejected', 'applied', 'forgotten');

-- Ensure at most one profile row per owner before promoting remaining candidates.
DELETE FROM memory_document m
WHERE m.kind = 'profile'
  AND m.status = 'candidate'
  AND EXISTS (
      SELECT 1 FROM memory_document p
      WHERE p.owner_id = m.owner_id AND p.kind = 'profile' AND p.status = 'confirmed'
  );

DELETE FROM memory_document m
WHERE m.kind = 'profile'
  AND m.id IN (
      SELECT id FROM (
          SELECT id, row_number() OVER (PARTITION BY owner_id ORDER BY updated_at DESC, id DESC) AS rn
          FROM memory_document
          WHERE kind = 'profile'
      ) ranked
      WHERE ranked.rn > 1
  );

-- Drop legacy check constraints on memory_document (kind/status/day_date/forgotten_at/base_memory_id).
DO $$
DECLARE
    con RECORD;
BEGIN
    FOR con IN
        SELECT c.conname
        FROM pg_constraint c
        JOIN pg_class t ON t.oid = c.conrelid
        JOIN pg_namespace n ON n.oid = t.relnamespace
        WHERE t.relname = 'memory_document'
          AND n.nspname = current_schema()
          AND c.contype = 'c'
          AND pg_get_constraintdef(c.oid) !~ 'source_channel'
    LOOP
        EXECUTE format('ALTER TABLE memory_document DROP CONSTRAINT IF EXISTS %I', con.conname);
    END LOOP;
END $$;

DROP INDEX IF EXISTS memory_base_candidate_idx;

ALTER TABLE memory_document
    DROP COLUMN IF EXISTS base_memory_id,
    DROP COLUMN IF EXISTS base_version,
    DROP COLUMN IF EXISTS forgotten_at;

UPDATE memory_document SET kind = 'episode' WHERE kind = 'daily';
UPDATE memory_document SET status = 'confirmed' WHERE status <> 'confirmed';

ALTER TABLE memory_document
    ADD CONSTRAINT memory_document_kind_check CHECK (kind IN ('profile', 'core', 'episode')),
    ADD CONSTRAINT memory_document_status_check CHECK (status IN ('confirmed')),
    ADD COLUMN IF NOT EXISTS prev_content TEXT,
    ADD COLUMN IF NOT EXISTS seq_ranges JSONB NOT NULL DEFAULT '[]'::jsonb,
    ADD COLUMN IF NOT EXISTS embedding vector(1024);

CREATE INDEX IF NOT EXISTS memory_document_embedding_idx
    ON memory_document USING hnsw (embedding vector_cosine_ops);
