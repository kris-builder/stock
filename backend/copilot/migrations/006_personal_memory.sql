CREATE TABLE memory_document (
    id UUID PRIMARY KEY DEFAULT copilot_uuidv7(),
    owner_id TEXT NOT NULL DEFAULT 'default',
    kind TEXT NOT NULL CHECK (kind IN ('profile', 'core', 'daily')),
    status TEXT NOT NULL CHECK (status IN ('confirmed', 'candidate', 'forgotten')),
    category TEXT NOT NULL DEFAULT 'general',
    title TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    day_date DATE,
    source_conversation_id TEXT,
    source_entry_id UUID REFERENCES chat_entry(id),
    source_channel TEXT NOT NULL CHECK (source_channel IN ('user', 'agent', 'dreaming')),
    version INTEGER NOT NULL DEFAULT 1,
    forgotten_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    fts_tsv TSVECTOR GENERATED ALWAYS AS (
        to_tsvector('simple'::regconfig, title || ' ' || content)
    ) STORED,
    CHECK (kind <> 'daily' OR day_date IS NOT NULL),
    CHECK ((status = 'forgotten') = (forgotten_at IS NOT NULL))
);

CREATE UNIQUE INDEX memory_confirmed_profile_idx ON memory_document (owner_id)
    WHERE kind = 'profile' AND status = 'confirmed';
CREATE INDEX memory_content_idx ON memory_document (owner_id, content_hash);
CREATE INDEX memory_search_idx ON memory_document USING gin (fts_tsv);

CREATE TABLE memory_revision (
    id UUID PRIMARY KEY DEFAULT copilot_uuidv7(),
    memory_id UUID NOT NULL REFERENCES memory_document(id),
    version INTEGER NOT NULL,
    action TEXT NOT NULL CHECK (action IN ('create', 'update', 'confirm', 'forget')),
    actor TEXT NOT NULL CHECK (actor IN ('user', 'agent', 'dreaming')),
    prev_status TEXT,
    new_status TEXT NOT NULL,
    prev_content TEXT,
    new_content TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    source_entry_id UUID REFERENCES chat_entry(id),
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (memory_id, version)
);

CREATE INDEX memory_user_revision_idx ON memory_revision (created_at, id) WHERE actor = 'user';

CREATE TABLE memory_consolidation_cursor (
    id UUID PRIMARY KEY DEFAULT copilot_uuidv7(),
    conversation_id TEXT NOT NULL UNIQUE,
    last_processed_seq BIGINT NOT NULL DEFAULT 0,
    cursor_version INTEGER NOT NULL DEFAULT 1,
    handoff_draft_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    last_notified_revision_id UUID REFERENCES memory_revision(id),
    last_run_status TEXT NOT NULL DEFAULT 'idle',
    last_error TEXT,
    consecutive_failures INTEGER NOT NULL DEFAULT 0,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);

CREATE TABLE epoch_memory_snapshot (
    id UUID PRIMARY KEY DEFAULT copilot_uuidv7(),
    conversation_id TEXT NOT NULL,
    epoch_seq BIGINT NOT NULL,
    owner_id TEXT NOT NULL,
    snapshot_json JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (conversation_id, epoch_seq)
);
