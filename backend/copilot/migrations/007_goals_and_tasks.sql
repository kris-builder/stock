DO $$
DECLARE conflicts text;
BEGIN
 SELECT string_agg(conversation_id || '/' || turn_id, ', ') INTO conflicts FROM (
  SELECT conversation_id,turn_id FROM chat_entry WHERE entry_type IN ('assistant_final','turn_failed')
  GROUP BY conversation_id,turn_id HAVING count(*)>1
 ) duplicates;
 IF conflicts IS NOT NULL THEN RAISE EXCEPTION 'Conflicting chat terminals: %', conflicts; END IF;
END $$;
CREATE UNIQUE INDEX chat_terminal ON chat_entry(conversation_id,turn_id)
 WHERE entry_type IN ('assistant_final','turn_failed');
ALTER TABLE epoch_memory_snapshot DROP CONSTRAINT epoch_memory_snapshot_conversation_id_epoch_seq_key,
 ADD UNIQUE(owner_id,conversation_id,epoch_seq);

CREATE TABLE owner_goal_seq (
 id UUID PRIMARY KEY DEFAULT copilot_uuidv7(), owner_id text NOT NULL UNIQUE,
 last_revision_seq bigint NOT NULL DEFAULT 0
);
CREATE TABLE copilot_goal (
 id UUID PRIMARY KEY DEFAULT copilot_uuidv7(), owner_id text NOT NULL,
 title text NOT NULL, objective text NOT NULL,
 status text NOT NULL CHECK(status IN ('active','paused','completed','cancelled')),
 source_type text NOT NULL CHECK(source_type IN ('user','agent','research_report')),
 source_conversation_id text, source_entry_id uuid REFERENCES chat_entry, source_ref_id text,
 task_type text, task_payload_json jsonb NOT NULL, schedule_type text NOT NULL
 CHECK(schedule_type IN ('none','once','interval','cron')), schedule_spec_json jsonb NOT NULL,
 timezone text NOT NULL DEFAULT 'Asia/Shanghai', next_run_at timestamptz,
 auth_scope_json jsonb NOT NULL, notification_prefs_json jsonb NOT NULL,
 version bigint NOT NULL DEFAULT 1, last_dispatched_at timestamptz,
 created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX goal_due ON copilot_goal(next_run_at) WHERE status='active';
CREATE TABLE goal_revision (
 id UUID PRIMARY KEY DEFAULT copilot_uuidv7(), goal_id uuid NOT NULL REFERENCES copilot_goal,
 owner_id text NOT NULL, revision_seq bigint NOT NULL, version bigint NOT NULL,
 action text NOT NULL, actor text NOT NULL, prev_status text, new_status text NOT NULL,
 snapshot_json jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(goal_id,version), UNIQUE(owner_id,revision_seq)
);
CREATE TABLE conversation_goal_cursor (
 id UUID PRIMARY KEY DEFAULT copilot_uuidv7(), owner_id text NOT NULL, conversation_id text NOT NULL,
 last_notified_revision_seq bigint NOT NULL DEFAULT 0, updated_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(owner_id,conversation_id)
);
CREATE TABLE background_task (
 id UUID PRIMARY KEY DEFAULT copilot_uuidv7(), owner_id text NOT NULL,
 source_channel text NOT NULL CHECK(source_channel IN ('http','agent','scheduler','event')),
 trigger_type text NOT NULL CHECK(trigger_type IN ('once','scheduled','event')),
 goal_id uuid REFERENCES copilot_goal, conversation_id text, turn_id text,
 task_type text NOT NULL, idempotency_key text, request_hash text NOT NULL,
 payload_json jsonb NOT NULL, payload_summary text NOT NULL,
 status text NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','running','succeeded','failed','cancelled')),
 stage text NOT NULL DEFAULT 'queued', progress integer NOT NULL DEFAULT 0 CHECK(progress BETWEEN 0 AND 100),
 error_code text, error_message text, retry_count integer NOT NULL DEFAULT 0, max_retries integer NOT NULL,
 next_retry_at timestamptz, worker_id text, heartbeat_at timestamptz, lease_expires_at timestamptz,
 execution_deadline_at timestamptz, lease_epoch bigint NOT NULL DEFAULT 0, cancel_requested_at timestamptz,
 result_ref_json jsonb, result_summary_json jsonb, created_at timestamptz NOT NULL DEFAULT now(),
 started_at timestamptz, finished_at timestamptz, updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX task_once ON background_task(owner_id,idempotency_key) WHERE idempotency_key IS NOT NULL;
CREATE INDEX task_queue ON background_task(status,next_retry_at,created_at);
CREATE INDEX task_goal ON background_task(goal_id);
CREATE TABLE task_event (
 id UUID PRIMARY KEY DEFAULT copilot_uuidv7(), task_id uuid NOT NULL REFERENCES background_task,
 owner_id text NOT NULL, lease_epoch bigint NOT NULL, event_type text NOT NULL, stage text,
 progress integer, detail_json jsonb NOT NULL DEFAULT '{}', created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX task_history ON task_event(task_id,created_at);
CREATE TABLE task_callback_outbox (
 id UUID PRIMARY KEY DEFAULT copilot_uuidv7(), task_id uuid NOT NULL REFERENCES background_task,
 owner_id text NOT NULL, consumer_name text NOT NULL, terminal_status text NOT NULL,
 payload_json jsonb NOT NULL, delivery_status text NOT NULL DEFAULT 'pending'
 CHECK(delivery_status IN ('pending','delivering','delivered','dead')),
 attempts integer NOT NULL DEFAULT 0, max_attempts integer NOT NULL, next_attempt_at timestamptz DEFAULT now(),
 worker_id text, lease_epoch bigint NOT NULL DEFAULT 0, lease_expires_at timestamptz, last_error text,
 delivered_at timestamptz, created_at timestamptz NOT NULL DEFAULT now(), UNIQUE(task_id,consumer_name)
);
CREATE TABLE task_callback_receipt (
 id UUID PRIMARY KEY DEFAULT copilot_uuidv7(), consumer_name text NOT NULL,
 task_id uuid NOT NULL REFERENCES background_task, processed_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(consumer_name,task_id)
);
CREATE TABLE chat_run_lease (
 run_id UUID PRIMARY KEY DEFAULT copilot_uuidv7(), owner_id text NOT NULL, conversation_id text NOT NULL,
 turn_id text NOT NULL, status text NOT NULL DEFAULT 'running'
 CHECK(status IN ('running','completed','cancelled','failed','recovered')),
 worker_id text NOT NULL, lease_epoch bigint NOT NULL DEFAULT 1, heartbeat_at timestamptz NOT NULL DEFAULT now(),
 lease_expires_at timestamptz NOT NULL, execution_deadline_at timestamptz NOT NULL,
 cancel_requested_at timestamptz, error_code text, started_at timestamptz NOT NULL DEFAULT now(),
 finished_at timestamptz, updated_at timestamptz NOT NULL DEFAULT now(), UNIQUE(conversation_id,turn_id)
);
CREATE UNIQUE INDEX chat_active ON chat_run_lease(owner_id,conversation_id) WHERE status='running';
