CREATE TABLE announcement_directory (
 id uuid PRIMARY KEY DEFAULT copilot_uuidv7(), symbol text NOT NULL, title text NOT NULL,
 announcement_type text, source_category text NOT NULL DEFAULT 'official_disclosure', source_name text NOT NULL,
 detail_url text NOT NULL, attachment_url text, attachment_format text, published_at timestamptz NOT NULL,
 published_precision text NOT NULL, report_period date, external_id text, retrieved_at timestamptz DEFAULT clock_timestamp(),
 metadata_json jsonb NOT NULL DEFAULT '{}', UNIQUE(symbol,detail_url,title,published_at)
);
CREATE INDEX directory_lookup ON announcement_directory(symbol,announcement_type,published_at DESC);
CREATE TABLE announcement_document (
 id uuid PRIMARY KEY DEFAULT copilot_uuidv7(), directory_id uuid NOT NULL REFERENCES announcement_directory,
 content_version integer NOT NULL, content_sha256 text NOT NULL, raw_bytes bytea NOT NULL,
 source_url text GENERATED ALWAYS AS (requested_url) STORED, requested_url text NOT NULL, final_url text NOT NULL, parse_status text NOT NULL, parser_version text,
 page_count integer, table_count integer, char_count integer, retrieved_at timestamptz DEFAULT clock_timestamp(),
 error_code text, UNIQUE(directory_id,content_version), UNIQUE(directory_id,content_sha256,parser_version), CHECK(encode(sha256(raw_bytes),'hex')=content_sha256)
);
CREATE FUNCTION visible_document(doc uuid, cutoff timestamptz) RETURNS boolean
LANGUAGE sql STABLE AS $$
 SELECT doc IS NULL OR doc=(SELECT a.id FROM announcement_document a
 WHERE a.directory_id=(SELECT directory_id FROM announcement_document WHERE id=doc)
 AND a.parse_status='parsed' AND (a.content_version=1 OR cutoff IS NULL OR a.retrieved_at<cutoff)
 ORDER BY a.content_version DESC LIMIT 1)
$$;
CREATE TABLE public_web_document (
 id uuid PRIMARY KEY DEFAULT copilot_uuidv7(), symbol text NOT NULL, requested_url text NOT NULL, final_url text,
 source_domain text, source_name text, title text, published_at timestamptz, published_precision text NOT NULL,
 retrieved_at timestamptz DEFAULT clock_timestamp(), fetch_status text NOT NULL, escalation_signals jsonb DEFAULT '[]',
 content_sha256 text, excerpt text
);
CREATE TABLE financial_metric_revision (
 id uuid PRIMARY KEY DEFAULT copilot_uuidv7(), source_name text NOT NULL, symbol text NOT NULL,
 report_period date NOT NULL, revision_seq bigint NOT NULL, observed_at timestamptz DEFAULT clock_timestamp(),
 published_at timestamptz, valuation_date date, content_sha256 text NOT NULL, payload jsonb NOT NULL,
 UNIQUE(source_name,symbol,report_period,revision_seq)
);
CREATE FUNCTION guard_source() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'immutable evidence'; END $$;
CREATE TRIGGER frozen_file BEFORE UPDATE OR DELETE ON announcement_document FOR EACH ROW EXECUTE FUNCTION guard_source();
CREATE TRIGGER frozen_revision BEFORE UPDATE OR DELETE ON financial_metric_revision FOR EACH ROW EXECUTE FUNCTION guard_source();

ALTER TABLE financial_metric_snapshot ADD COLUMN valuation_date date;
CREATE FUNCTION append_revision() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
 data jsonb := (to_jsonb(NEW)-'id'-'updated_at') || jsonb_build_object('published_at',to_char(NEW.published_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"'));
 fingerprint text := encode(sha256(convert_to(data::text,'UTF8')),'hex');
 prev financial_metric_revision;
BEGIN
 -- Snapshot upsert already holds the unique (symbol,report_period) row lock.
 SELECT * INTO prev FROM financial_metric_revision WHERE source_name=NEW.source_name AND symbol=NEW.symbol
 AND report_period=NEW.report_period ORDER BY revision_seq DESC LIMIT 1 FOR UPDATE;
 IF prev.content_sha256 IS DISTINCT FROM fingerprint THEN
 INSERT INTO financial_metric_revision(source_name,symbol,report_period,revision_seq,published_at,valuation_date,content_sha256,payload)
 VALUES(NEW.source_name,NEW.symbol,NEW.report_period,coalesce(prev.revision_seq,0)+1,NEW.published_at,NEW.valuation_date,fingerprint,data);
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER record_revision AFTER INSERT OR UPDATE ON financial_metric_snapshot FOR EACH ROW EXECUTE FUNCTION append_revision();

CREATE FUNCTION classify_material() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF NEW.document_id IS NOT NULL THEN RETURN NEW; END IF;
 IF NEW.content_markdown LIKE '%巨潮资讯网法定信息披露%' THEN
 NEW.source_category:='official_disclosure'; NEW.content_kind:='directory_placeholder';
 INSERT INTO announcement_directory(symbol,title,source_name,detail_url,published_at,published_precision)
 VALUES(NEW.symbol,NEW.title,NEW.source_name,NEW.source_url,NEW.published_at,
 CASE WHEN (NEW.published_at AT TIME ZONE 'Asia/Shanghai')::time = time '00:00' THEN 'date_only' ELSE 'timestamp' END) ON CONFLICT DO NOTHING;
 ELSIF NEW.source_name='东方财富基金公告' THEN
 NEW.source_category:='fund_disclosure'; NEW.content_kind:='directory_placeholder';
 ELSIF NEW.source_name ~ '东财|财联社|东方财富' OR NEW.source_url ~ '^https?://(finance.eastmoney.com|www.cls.cn)/' THEN
 NEW.source_category:='media_news'; NEW.content_kind:='media_summary';
 END IF;
 IF NEW.published_at AT TIME ZONE 'Asia/Shanghai' = date_trunc('day',NEW.published_at AT TIME ZONE 'Asia/Shanghai') THEN
 NEW.published_precision:='date_only';
 ELSIF NEW.source_category<>'unknown' OR TG_OP='INSERT' THEN NEW.published_precision:='timestamp';
 END IF;
 RETURN NEW;
END $$;
DO $$
DECLARE tbl text;
BEGIN
 FOREACH tbl IN ARRAY ARRAY['announcement_parent','announcement_chunk'] LOOP
 EXECUTE format('ALTER TABLE %I ADD COLUMN source_category text DEFAULT ''unknown'', ADD COLUMN content_kind text DEFAULT ''legacy_unverified'',
 ADD COLUMN published_precision text DEFAULT ''unknown'', ADD COLUMN document_id uuid REFERENCES announcement_document,
 ADD COLUMN page_number int, ADD COLUMN paragraph_index int, ADD COLUMN content_version int,
 ADD COLUMN retrieved_at timestamptz DEFAULT clock_timestamp(), ADD COLUMN table_metadata_json jsonb DEFAULT ''[]''',tbl);
 EXECUTE format('CREATE INDEX ON %I(document_id)',tbl);
 EXECUTE format('CREATE TRIGGER classify BEFORE INSERT OR UPDATE ON %I FOR EACH ROW EXECUTE FUNCTION classify_material()',tbl);
 EXECUTE format('UPDATE %I SET source_category=source_category',tbl);
 END LOOP;
END $$;
