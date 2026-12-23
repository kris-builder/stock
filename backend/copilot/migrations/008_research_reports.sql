CREATE TABLE research_plan (
 id UUID PRIMARY KEY DEFAULT copilot_uuidv7(), owner_id text NOT NULL,
 symbol text NOT NULL, as_of timestamptz NOT NULL, parent_report_id uuid,
 version integer NOT NULL DEFAULT 1, source_channel text NOT NULL DEFAULT 'http',
 spec jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX research_plans ON research_plan(owner_id,created_at);
CREATE TABLE research_receipt (
 id UUID PRIMARY KEY DEFAULT copilot_uuidv7(), owner_id text NOT NULL, key text NOT NULL,
 fingerprint text NOT NULL, response jsonb NOT NULL, UNIQUE(owner_id,key)
);
CREATE TABLE research_plan_version (
 id UUID PRIMARY KEY DEFAULT copilot_uuidv7(), plan_id uuid NOT NULL REFERENCES research_plan,
 version integer NOT NULL, spec jsonb NOT NULL, UNIQUE(plan_id,version)
);
CREATE TABLE research_run (
 id UUID PRIMARY KEY DEFAULT copilot_uuidv7(), owner_id text NOT NULL, symbol text NOT NULL,
 task_id uuid NOT NULL UNIQUE REFERENCES background_task, plan_id uuid NOT NULL, plan_version integer NOT NULL,
 FOREIGN KEY(plan_id,plan_version) REFERENCES research_plan_version(plan_id,version),
 is_initial_start boolean NOT NULL, retry_of_task_id uuid UNIQUE REFERENCES background_task,
 budget_id uuid NOT NULL REFERENCES background_task, as_of timestamptz NOT NULL, total_deadline_at timestamptz,
 supplement_version integer NOT NULL DEFAULT 0, supplements jsonb NOT NULL DEFAULT '[]',
 published_report_id uuid, stop_reason text
);
CREATE UNIQUE INDEX research_run_initial_start_uidx ON research_run (plan_id, plan_version) WHERE is_initial_start = TRUE;
CREATE TABLE research_run_step (
 id UUID PRIMARY KEY DEFAULT copilot_uuidv7(), run_id uuid NOT NULL REFERENCES research_run,
 step_key text NOT NULL, phase text NOT NULL, question text NOT NULL, source_scope text NOT NULL,
 input_version integer NOT NULL, attempt_no integer NOT NULL, lease_epoch bigint NOT NULL,
 status text NOT NULL, detail jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(run_id,step_key)
);
CREATE TABLE research_evidence_snapshot (
 id UUID PRIMARY KEY DEFAULT copilot_uuidv7(), owner_id text NOT NULL, run_id uuid NOT NULL REFERENCES research_run,
 step_id uuid NOT NULL REFERENCES research_run_step, symbol text NOT NULL, published_at timestamptz NOT NULL,
 published_precision text NOT NULL CHECK(published_precision IN ('timestamp','date_only','unknown')),
 report_period date, retrieved_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 content jsonb NOT NULL, content_sha256 text NOT NULL
);
CREATE INDEX research_evidence_run ON research_evidence_snapshot(run_id);
CREATE TABLE research_report (
 id UUID PRIMARY KEY DEFAULT copilot_uuidv7(), owner_id text NOT NULL, task_id uuid NOT NULL UNIQUE REFERENCES background_task,
 run_id uuid NOT NULL UNIQUE REFERENCES research_run, symbol text NOT NULL, as_of timestamptz NOT NULL,
 parent_report_id uuid REFERENCES research_report, branch_id uuid NOT NULL UNIQUE DEFAULT copilot_uuidv7(),
 delivery_status text NOT NULL CHECK(delivery_status IN ('complete','partial')),
 content jsonb NOT NULL, content_sha256 text NOT NULL, created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX research_reports ON research_report(owner_id,created_at);
ALTER TABLE research_plan ADD FOREIGN KEY(parent_report_id) REFERENCES research_report;
ALTER TABLE research_run ADD FOREIGN KEY(published_report_id) REFERENCES research_report;
CREATE TABLE research_report_section (
 id UUID PRIMARY KEY DEFAULT copilot_uuidv7(), report_id uuid NOT NULL REFERENCES research_report,
 section text NOT NULL, content jsonb NOT NULL, content_sha256 text NOT NULL, UNIQUE(report_id,section)
);
CREATE FUNCTION research_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'Immutable research record'; END $$;
CREATE TRIGGER immutable BEFORE UPDATE OR DELETE ON research_report FOR EACH ROW EXECUTE FUNCTION research_immutable();
CREATE TRIGGER immutable BEFORE UPDATE OR DELETE ON research_report_section FOR EACH ROW EXECUTE FUNCTION research_immutable();
CREATE TRIGGER immutable BEFORE UPDATE OR DELETE ON research_evidence_snapshot FOR EACH ROW EXECUTE FUNCTION research_immutable();
CREATE TRIGGER immutable BEFORE UPDATE OR DELETE ON research_plan_version FOR EACH ROW EXECUTE FUNCTION research_immutable();
CREATE TABLE research_budget_ledger (
 id UUID PRIMARY KEY DEFAULT copilot_uuidv7(), owner_id text NOT NULL, scope_type text NOT NULL CHECK(scope_type IN ('plan','task')),
 scope_id uuid NOT NULL, reservation_id uuid NOT NULL UNIQUE DEFAULT copilot_uuidv7(),
 attempt_no integer NOT NULL, lease_epoch bigint NOT NULL, pricing_version text NOT NULL,
 usage_source text NOT NULL CHECK(usage_source IN ('actual','estimated')),
 status text NOT NULL CHECK(status IN ('reserved','settled','released','unknown_held')),
 steps integer NOT NULL DEFAULT 0, searches integer NOT NULL DEFAULT 0, model_calls integer NOT NULL DEFAULT 0,
 tokens bigint NOT NULL DEFAULT 0, duration_ms bigint NOT NULL DEFAULT 0, cost_usd NUMERIC(20,6) NOT NULL DEFAULT 0,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(), settled_at timestamptz,
 CHECK(least(steps,searches,model_calls,tokens,duration_ms,cost_usd)>=0)
);
CREATE INDEX research_usage ON research_budget_ledger(scope_type,scope_id);
