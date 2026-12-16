CREATE TABLE IF NOT EXISTS announcement_parent (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    symbol TEXT NOT NULL,
    title TEXT NOT NULL,
    source_url TEXT NOT NULL,
    published_at TIMESTAMPTZ NOT NULL,
    source_name TEXT NOT NULL,
    parent_index INTEGER NOT NULL,
    section_path TEXT NOT NULL DEFAULT '',
    content_markdown TEXT NOT NULL,
    has_table BOOLEAN NOT NULL DEFAULT FALSE
);

CREATE INDEX IF NOT EXISTS announcement_parent_doc_idx
    ON announcement_parent (symbol, title, source_url, published_at, parent_index);

ALTER TABLE announcement_chunk
    ADD COLUMN IF NOT EXISTS parent_id UUID REFERENCES announcement_parent(id) ON DELETE CASCADE,
    ADD COLUMN IF NOT EXISTS section_path TEXT NOT NULL DEFAULT '';

CREATE INDEX IF NOT EXISTS announcement_chunk_parent_idx
    ON announcement_chunk (parent_id);
