ALTER TABLE copilot_goal
 ADD origin_report_id uuid REFERENCES research_report,
 ADD latest_report_id uuid REFERENCES research_report,
 ADD last_checked_at timestamptz, ADD last_sync_at timestamptz,
 ADD covered_through timestamptz, ADD sync_error text, ADD next_sync_retry_at timestamptz,
 ADD baseline_established_at timestamptz, ADD pending_visible_json jsonb NOT NULL DEFAULT '[]',
 ADD observed_json jsonb NOT NULL DEFAULT '{}', ADD watch_version integer NOT NULL DEFAULT 1;

CREATE TABLE proactive_event_log (
 id UUID PRIMARY KEY DEFAULT copilot_uuidv7(), owner_id text NOT NULL,
 goal_id uuid NOT NULL REFERENCES copilot_goal, goal_version integer NOT NULL, symbol text NOT NULL,
 event_type text NOT NULL CHECK(event_type IN ('announcement','price_anomaly','schedule')),
 event_key text NOT NULL CHECK(event_key<>''), event_fingerprint text NOT NULL,
 event_time timestamptz NOT NULL, first_observed_at timestamptz NOT NULL,
 status text NOT NULL CHECK(status IN ('pending','waiting_data','waiting_budget','dispatched','completed','suppressed','failed')),
 decision text, task_id uuid REFERENCES background_task, report_id uuid REFERENCES research_report,
 attempts integer NOT NULL DEFAULT 0, detail_json jsonb NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(owner_id,goal_id,event_key)
);
CREATE INDEX proactive_queue ON proactive_event_log(goal_id,status,first_observed_at);
ALTER TABLE background_task ADD goal_version integer, ADD event_log_id uuid REFERENCES proactive_event_log;

CREATE TABLE proactive_notification (
 id UUID PRIMARY KEY DEFAULT copilot_uuidv7(), owner_id text NOT NULL,
 goal_id uuid NOT NULL REFERENCES copilot_goal, goal_version integer NOT NULL, symbol text NOT NULL,
 event_log_id uuid REFERENCES proactive_event_log, task_id uuid REFERENCES background_task,
 report_id uuid REFERENCES research_report, parent_report_id uuid REFERENCES research_report,
 event_fingerprint text NOT NULL, autonomy_level integer NOT NULL CHECK(autonomy_level BETWEEN 1 AND 4),
 status text NOT NULL CHECK(status IN ('pending','deferred','delivered','suppressed')),
 value_reason text NOT NULL, title text NOT NULL, summary text NOT NULL, payload_json jsonb NOT NULL,
 deliver_after timestamptz, delivered_at timestamptz, read_at timestamptz, dismissed_at timestamptz,
 created_at timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX proactive_once ON proactive_notification(event_log_id) WHERE event_log_id IS NOT NULL;
CREATE INDEX proactive_due ON proactive_notification(owner_id,status,deliver_after);
CREATE INDEX proactive_duplicate ON proactive_notification(owner_id,goal_id,event_fingerprint,delivered_at DESC);
CREATE INDEX proactive_quota ON proactive_notification(owner_id,delivered_at DESC);
