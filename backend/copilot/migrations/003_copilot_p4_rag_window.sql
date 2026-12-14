ALTER TABLE announcement_chunk
    ADD COLUMN IF NOT EXISTS chunk_index INTEGER;

CREATE INDEX IF NOT EXISTS announcement_chunk_doc_order_idx
    ON announcement_chunk (symbol, title, source_url, published_at, chunk_index);
