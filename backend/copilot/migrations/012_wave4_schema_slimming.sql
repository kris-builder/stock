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

-- Section 3: Consolidate research/task/announcement tables to <= 14 core tables & drop 14 retired tables

-- 3.1 Remove announcement_parent FK dependency from announcement_chunk before dropping announcement_parent.
DO $$
DECLARE
    con RECORD;
BEGIN
    IF to_regclass(format('%I.announcement_chunk', current_schema())) IS NOT NULL THEN
        FOR con IN
            SELECT c.conname
            FROM pg_constraint c
            JOIN pg_class t ON t.oid = c.conrelid
            JOIN pg_namespace n ON n.oid = t.relnamespace
            JOIN pg_class rt ON rt.oid = c.confrelid
            WHERE t.relname = 'announcement_chunk'
              AND n.nspname = current_schema()
              AND c.contype = 'f'
              AND rt.relname = 'announcement_parent'
        LOOP
            EXECUTE format('ALTER TABLE announcement_chunk DROP CONSTRAINT IF EXISTS %I', con.conname);
        END LOOP;

        IF EXISTS (
            SELECT 1 FROM information_schema.columns
            WHERE table_schema = current_schema()
              AND table_name = 'announcement_chunk'
              AND column_name = 'parent_id'
        ) THEN
            UPDATE announcement_chunk SET parent_id = NULL WHERE parent_id IS NOT NULL;
        END IF;
    END IF;
END $$;

DROP INDEX IF EXISTS announcement_chunk_parent_idx;

-- 3.2 Consolidate research_report into a single self-contained report table (preserve data across 011->012 upgrade).
DROP TRIGGER IF EXISTS immutable ON research_report;

DO $$
DECLARE
    con RECORD;
BEGIN
    FOR con IN
        SELECT c.conname
        FROM pg_constraint c
        JOIN pg_class t ON t.oid = c.conrelid
        JOIN pg_namespace n ON n.oid = t.relnamespace
        JOIN pg_class rt ON rt.oid = c.confrelid
        WHERE t.relname = 'research_report'
          AND n.nspname = current_schema()
          AND c.contype = 'f'
          AND rt.relname = 'research_run'
    LOOP
        EXECUTE format('ALTER TABLE research_report DROP CONSTRAINT IF EXISTS %I', con.conname);
    END LOOP;
END $$;

ALTER TABLE research_report
    ADD COLUMN IF NOT EXISTS origin_report_id UUID REFERENCES research_report(id),
    ADD COLUMN IF NOT EXISTS status TEXT NOT NULL DEFAULT 'complete',
    ADD COLUMN IF NOT EXISTS summary TEXT NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS markdown_report TEXT NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS report_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    ADD COLUMN IF NOT EXISTS evidence_refs_json JSONB NOT NULL DEFAULT '[]'::jsonb;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint c
        JOIN pg_class t ON t.oid = c.conrelid
        JOIN pg_namespace n ON n.oid = t.relnamespace
        WHERE t.relname = 'research_report'
          AND n.nspname = current_schema()
          AND c.conname = 'research_report_status_check'
    ) THEN
        ALTER TABLE research_report
            ADD CONSTRAINT research_report_status_check CHECK (status IN ('complete', 'partial'));
    END IF;
END $$;

DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = current_schema()
          AND table_name = 'research_report'
          AND column_name = 'content'
    ) THEN
        UPDATE research_report
        SET status = CASE WHEN delivery_status IN ('complete', 'partial') THEN delivery_status ELSE 'complete' END,
            summary = COALESCE(content->>'summary', ''),
            markdown_report = COALESCE(content->>'markdown_report', ''),
            report_json = COALESCE(content, '{}'::jsonb),
            evidence_refs_json = COALESCE(content->'evidence_refs', '[]'::jsonb)
        WHERE report_json = '{}'::jsonb AND content IS NOT NULL;
    END IF;
END $$;

ALTER TABLE research_report
    DROP COLUMN IF EXISTS run_id,
    DROP COLUMN IF EXISTS content;

CREATE INDEX IF NOT EXISTS research_report_symbol_created_idx
    ON research_report (owner_id, symbol, created_at DESC, id DESC);

CREATE TRIGGER immutable
    BEFORE UPDATE OR DELETE ON research_report
    FOR EACH ROW EXECUTE FUNCTION research_immutable();

-- 3.3 Consolidate research task state directly into background_task (absorb research_plan / research_run / steps / evidence).
ALTER TABLE background_task
    ADD COLUMN IF NOT EXISTS symbol TEXT,
    ADD COLUMN IF NOT EXISTS depth TEXT,
    ADD COLUMN IF NOT EXISTS as_of TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS spec_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    ADD COLUMN IF NOT EXISTS steps_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    ADD COLUMN IF NOT EXISTS evidence_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    ADD COLUMN IF NOT EXISTS supplements_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    ADD COLUMN IF NOT EXISTS supplement_version INTEGER NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS parent_report_id UUID REFERENCES research_report(id),
    ADD COLUMN IF NOT EXISTS origin_report_id UUID REFERENCES research_report(id),
    ADD COLUMN IF NOT EXISTS published_report_id UUID REFERENCES research_report(id),
    ADD COLUMN IF NOT EXISTS retry_of_task_id UUID UNIQUE REFERENCES background_task(id),
    ADD COLUMN IF NOT EXISTS budget_id UUID REFERENCES background_task(id),
    ADD COLUMN IF NOT EXISTS total_deadline_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS stop_reason TEXT,
    ADD COLUMN IF NOT EXISTS progress_text TEXT NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS notification_id UUID REFERENCES proactive_notification(id) ON DELETE SET NULL;

-- Backfill existing research_run / plan / step / evidence rows during 011->012 upgrade before dropping retired tables.
DO $$
BEGIN
    IF to_regclass(format('%I.research_run', current_schema())) IS NOT NULL THEN
        UPDATE background_task t
        SET symbol = COALESCE(t.symbol, r.symbol),
            depth = COALESCE(t.depth, v.spec->>'depth', 'quick'),
            as_of = COALESCE(t.as_of, r.as_of),
            spec_json = CASE WHEN t.spec_json = '{}'::jsonb THEN COALESCE(v.spec, '{}'::jsonb) ELSE t.spec_json END,
            supplements_json = CASE WHEN t.supplements_json = '[]'::jsonb THEN COALESCE(r.supplements, '[]'::jsonb) ELSE t.supplements_json END,
            supplement_version = GREATEST(t.supplement_version, r.supplement_version),
            parent_report_id = COALESCE(t.parent_report_id, p.parent_report_id),
            published_report_id = COALESCE(t.published_report_id, r.published_report_id),
            retry_of_task_id = COALESCE(t.retry_of_task_id, r.retry_of_task_id),
            budget_id = COALESCE(t.budget_id, r.budget_id),
            total_deadline_at = COALESCE(t.total_deadline_at, r.total_deadline_at),
            stop_reason = COALESCE(t.stop_reason, r.stop_reason)
        FROM research_run r
        LEFT JOIN research_plan_version v ON v.plan_id = r.plan_id AND v.version = r.plan_version
        LEFT JOIN research_plan p ON p.id = r.plan_id
        WHERE t.id = r.task_id;

        IF to_regclass(format('%I.research_run_step', current_schema())) IS NOT NULL THEN
            UPDATE background_task t
            SET steps_json = sub.steps
            FROM (
                SELECT r.task_id,
                       COALESCE(
                           jsonb_agg(
                               jsonb_build_object(
                                   'id', s.id::text,
                                   'step_key', s.step_key,
                                   'phase', s.phase,
                                   'question', s.question,
                                   'source_scope', s.source_scope,
                                   'input_version', s.input_version,
                                   'attempt_no', s.attempt_no,
                                   'lease_epoch', s.lease_epoch,
                                   'status', s.status,
                                   'detail', s.detail,
                                   'created_at', s.created_at
                               ) ORDER BY s.id
                           ),
                           '[]'::jsonb
                       ) AS steps
                FROM research_run r
                JOIN research_run_step s ON s.run_id = r.id
                GROUP BY r.task_id
            ) sub
            WHERE t.id = sub.task_id
              AND t.steps_json = '[]'::jsonb;
        END IF;

        IF to_regclass(format('%I.research_evidence_snapshot', current_schema())) IS NOT NULL THEN
            UPDATE background_task t
            SET evidence_json = sub.items
            FROM (
                SELECT r.task_id,
                       COALESCE(
                           jsonb_agg(
                               jsonb_build_object(
                                   'id', e.id::text,
                                   'task_id', r.task_id::text,
                                   'owner_id', e.owner_id,
                                   'step_id', e.step_id::text,
                                   'question', COALESCE(s.question, ''),
                                   'phase', COALESCE(s.phase, 'gather'),
                                   'source_scope', COALESCE(s.source_scope, ''),
                                   'symbol', e.symbol,
                                   'published_at', e.published_at,
                                   'published_precision',
                                       CASE
                                           WHEN e.published_precision = 'unknown'
                                                AND e.content->>'published_precision' = 'retrieved_at'
                                           THEN 'retrieved_at'
                                           ELSE e.published_precision
                                       END,
                                   'report_period', e.report_period,
                                   'retrieved_at', e.retrieved_at,
                                   'content', e.content,
                                   'content_sha256', e.content_sha256
                               ) ORDER BY e.id
                           ),
                           '[]'::jsonb
                       ) AS items
                FROM research_run r
                JOIN research_evidence_snapshot e ON e.run_id = r.id
                LEFT JOIN research_run_step s ON s.id = e.step_id
                GROUP BY r.task_id
            ) sub
            WHERE t.id = sub.task_id
              AND t.evidence_json = '[]'::jsonb;
        END IF;
    END IF;
END $$;

DROP INDEX IF EXISTS task_goal;
ALTER TABLE background_task
    DROP COLUMN IF EXISTS goal_id,
    DROP COLUMN IF EXISTS heartbeat_at;

CREATE INDEX IF NOT EXISTS background_task_symbol_active_idx
    ON background_task (owner_id, symbol, created_at DESC)
    WHERE task_type = 'stock_research' AND status IN ('pending', 'running') AND cancel_requested_at IS NULL;

CREATE INDEX IF NOT EXISTS background_task_budget_idx
    ON background_task (budget_id)
    WHERE budget_id IS NOT NULL;

-- 3.4 Drop all 14 retired tables cleanly (total 22 tables dropped from 35-table peak -> 14 core tables remaining).
DO $$
BEGIN
    EXECUTE format('DROP TABLE IF EXISTS %I.announcement_parent CASCADE', current_schema());
    EXECUTE format('DROP TABLE IF EXISTS %I.operation_receipt CASCADE', current_schema());
    EXECUTE format('DROP TABLE IF EXISTS %I.research_receipt CASCADE', current_schema());
    EXECUTE format('DROP TABLE IF EXISTS %I.research_budget_ledger CASCADE', current_schema());
    EXECUTE format('DROP TABLE IF EXISTS %I.research_report_section CASCADE', current_schema());
    EXECUTE format('DROP TABLE IF EXISTS %I.research_evidence_snapshot CASCADE', current_schema());
    EXECUTE format('DROP TABLE IF EXISTS %I.research_run_step CASCADE', current_schema());
    EXECUTE format('DROP TABLE IF EXISTS %I.research_run CASCADE', current_schema());
    EXECUTE format('DROP TABLE IF EXISTS %I.research_plan_version CASCADE', current_schema());
    EXECUTE format('DROP TABLE IF EXISTS %I.research_plan CASCADE', current_schema());
    EXECUTE format('DROP TABLE IF EXISTS %I.task_callback_receipt CASCADE', current_schema());
    EXECUTE format('DROP TABLE IF EXISTS %I.task_callback_outbox CASCADE', current_schema());
    EXECUTE format('DROP TABLE IF EXISTS %I.task_event CASCADE', current_schema());
    EXECUTE format('DROP TABLE IF EXISTS %I.chat_run_lease CASCADE', current_schema());
END $$;
