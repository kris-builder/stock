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

-- Section 2: Light watchlist alerts + slim proactive_notification + drop legacy goal/event tables

ALTER TABLE watchlist_item
    ADD COLUMN IF NOT EXISTS watch_focus TEXT NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS alert_enabled BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN IF NOT EXISTS quiet_start TEXT NOT NULL DEFAULT '22:00',
    ADD COLUMN IF NOT EXISTS quiet_end TEXT NOT NULL DEFAULT '08:00',
    ADD COLUMN IF NOT EXISTS daily_limit INTEGER NOT NULL DEFAULT 3,
    ADD COLUMN IF NOT EXISTS anomaly_pct_threshold NUMERIC(10,4) NOT NULL DEFAULT 3.0,
    ADD COLUMN IF NOT EXISTS volume_ratio_threshold NUMERIC(10,4) NOT NULL DEFAULT 1.8,
    ADD COLUMN IF NOT EXISTS observed_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    ADD COLUMN IF NOT EXISTS last_checked_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp();

ALTER TABLE watchlist_item
    ALTER COLUMN updated_at SET DEFAULT clock_timestamp();

CREATE INDEX IF NOT EXISTS watchlist_item_alert_enabled_idx
    ON watchlist_item (symbol)
    WHERE alert_enabled = TRUE;

-- Clear foreign-key dependencies from background_task to copilot_goal / proactive_event_log.
DO $$
DECLARE
    con RECORD;
BEGIN
    IF to_regclass(format('%I.background_task', current_schema())) IS NOT NULL THEN
        FOR con IN
            SELECT c.conname
            FROM pg_constraint c
            JOIN pg_class t ON t.oid = c.conrelid
            JOIN pg_namespace n ON n.oid = t.relnamespace
            JOIN pg_class rt ON rt.oid = c.confrelid
            WHERE t.relname = 'background_task'
              AND n.nspname = current_schema()
              AND c.contype = 'f'
              AND rt.relname IN ('copilot_goal', 'proactive_event_log')
        LOOP
            EXECUTE format('ALTER TABLE background_task DROP CONSTRAINT IF EXISTS %I', con.conname);
        END LOOP;

        IF EXISTS (
            SELECT 1 FROM information_schema.columns
            WHERE table_schema = current_schema()
              AND table_name = 'background_task'
              AND column_name = 'goal_id'
        ) THEN
            UPDATE background_task SET goal_id = NULL WHERE goal_id IS NOT NULL;
        END IF;

        ALTER TABLE background_task
            DROP COLUMN IF EXISTS event_log_id,
            DROP COLUMN IF EXISTS goal_version;
    END IF;
END $$;

-- Preserve core rows (if upgrading from 010/011) before rebuilding slim proactive_notification.
DO $$
DECLARE
    has_legacy BOOLEAN;
BEGIN
    SELECT EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = current_schema()
          AND table_name = 'proactive_notification'
          AND column_name = 'goal_id'
    ) INTO has_legacy;

    IF has_legacy THEN
        CREATE TEMP TABLE _w4b_legacy_notifications ON COMMIT DROP AS
        SELECT
            id,
            symbol,
            'announcement'::text AS event_type,
            event_fingerprint,
            title,
            summary,
            ''::text AS source_url,
            ''::text AS source_title,
            report_id,
            CASE
                WHEN status IN ('delivered', 'deferred', 'suppressed') THEN status
                ELSE 'suppressed'
            END AS status,
            deliver_after,
            delivered_at,
            read_at,
            dismissed_at,
            COALESCE(payload_json, '{}'::jsonb) AS payload_json,
            created_at
        FROM proactive_notification;

        EXECUTE format('DROP TABLE IF EXISTS %I.proactive_notification CASCADE', current_schema());
    END IF;

    EXECUTE format('DROP TABLE IF EXISTS %I.proactive_event_log CASCADE', current_schema());
    EXECUTE format('DROP TABLE IF EXISTS %I.conversation_goal_cursor CASCADE', current_schema());
    EXECUTE format('DROP TABLE IF EXISTS %I.goal_revision CASCADE', current_schema());
    EXECUTE format('DROP TABLE IF EXISTS %I.owner_goal_seq CASCADE', current_schema());
    EXECUTE format('DROP TABLE IF EXISTS %I.copilot_goal CASCADE', current_schema());

    EXECUTE format($sql$
        CREATE TABLE IF NOT EXISTS %I.proactive_notification (
            id UUID PRIMARY KEY DEFAULT copilot_uuidv7(),
            symbol TEXT NOT NULL,
            event_type TEXT NOT NULL CHECK (event_type IN ('announcement', 'price_anomaly')),
            event_fingerprint TEXT NOT NULL,
            title TEXT NOT NULL,
            summary TEXT NOT NULL,
            source_url TEXT NOT NULL DEFAULT '',
            source_title TEXT NOT NULL DEFAULT '',
            report_id UUID,
            status TEXT NOT NULL DEFAULT 'delivered' CHECK (status IN ('delivered', 'deferred', 'suppressed')),
            deliver_after TIMESTAMPTZ,
            delivered_at TIMESTAMPTZ,
            read_at TIMESTAMPTZ,
            dismissed_at TIMESTAMPTZ,
            payload_json JSONB NOT NULL DEFAULT '{}'::jsonb,
            created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
        )
    $sql$, current_schema());

    IF has_legacy THEN
        INSERT INTO proactive_notification (
            id, symbol, event_type, event_fingerprint, title, summary,
            source_url, source_title, report_id, status,
            deliver_after, delivered_at, read_at, dismissed_at, payload_json, created_at
        )
        SELECT
            id, symbol, event_type, event_fingerprint, title, summary,
            source_url, source_title, report_id, status,
            deliver_after, delivered_at, read_at, dismissed_at, payload_json, created_at
        FROM _w4b_legacy_notifications
        ON CONFLICT (id) DO NOTHING;
    END IF;
END $$;

CREATE INDEX IF NOT EXISTS proactive_notification_due_idx
    ON proactive_notification (status, deliver_after)
    WHERE status = 'deferred';

CREATE INDEX IF NOT EXISTS proactive_notification_dedup_idx
    ON proactive_notification (symbol, event_fingerprint, delivered_at DESC);

CREATE INDEX IF NOT EXISTS proactive_notification_delivered_idx
    ON proactive_notification (delivered_at DESC)
    WHERE status = 'delivered' AND dismissed_at IS NULL;

CREATE INDEX IF NOT EXISTS proactive_notification_quota_idx
    ON proactive_notification (delivered_at DESC)
    WHERE delivered_at IS NOT NULL;
