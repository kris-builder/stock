DROP TRIGGER IF EXISTS record_revision ON financial_metric_snapshot CASCADE;
DROP FUNCTION IF EXISTS append_revision() CASCADE;
DROP TABLE IF EXISTS financial_metric_revision CASCADE;
DROP TABLE IF EXISTS public_web_document CASCADE;

DROP TRIGGER IF EXISTS frozen_file ON announcement_document CASCADE;
DROP FUNCTION IF EXISTS guard_source() CASCADE;

-- DROP COLUMN also removes the dependent SHA check, regardless of its generated name.
-- Legacy metadata stays addressable. A later download can fill in the path by hash.
ALTER TABLE announcement_document ADD COLUMN IF NOT EXISTS file_path text;
ALTER TABLE announcement_document DROP COLUMN IF EXISTS raw_bytes;
