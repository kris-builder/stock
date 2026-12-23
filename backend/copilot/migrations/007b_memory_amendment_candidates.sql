ALTER TABLE memory_document
    ADD COLUMN base_memory_id UUID REFERENCES memory_document(id),
    ADD COLUMN base_version INTEGER,
    ADD CHECK ((base_memory_id IS NULL) = (base_version IS NULL)),
    ADD CHECK (base_memory_id IS NULL OR base_memory_id <> id),
    DROP CONSTRAINT memory_document_status_check,
    ADD CHECK (status IN ('confirmed', 'candidate', 'forgotten', 'rejected', 'applied'));

CREATE INDEX memory_base_candidate_idx ON memory_document (owner_id, base_memory_id)
    WHERE status = 'candidate' AND base_memory_id IS NOT NULL;

ALTER TABLE memory_revision
    DROP CONSTRAINT memory_revision_action_check,
    ADD CHECK (action IN ('create', 'update', 'confirm', 'forget', 'reject', 'apply'));

DO $$
DECLARE affected bigint;
BEGIN
    SELECT count(*) INTO affected
    FROM memory_document d
    JOIN LATERAL (
        SELECT action, actor, prev_status FROM memory_revision
        WHERE memory_id=d.id ORDER BY version DESC LIMIT 1
    ) r ON true
    WHERE d.status='candidate' AND d.base_memory_id IS NULL
      AND r.action='update' AND r.actor='agent' AND r.prev_status='confirmed';
    IF affected > 0 THEN
        RAISE NOTICE '% demoted memories. Inspect with python -m backend.copilot.memory_recovery --dry-run', affected;
    END IF;
END $$;
