CREATE OR REPLACE FUNCTION copilot_uuidv7() RETURNS UUID AS $$
DECLARE
    ts_ms BIGINT := floor(extract(epoch FROM clock_timestamp()) * 1000)::BIGINT;
    raw_bytes BYTEA := overlay(
        uuid_send(gen_random_uuid())
        PLACING substring(int8send(ts_ms) FROM 3 FOR 6)
        FROM 1 FOR 6
    );
BEGIN
    raw_bytes := set_byte(raw_bytes, 6, (get_byte(raw_bytes, 6) & 15) | 112);
    raw_bytes := set_byte(raw_bytes, 8, (get_byte(raw_bytes, 8) & 63) | 128);
    RETURN encode(raw_bytes, 'hex')::UUID;
END;
$$ LANGUAGE plpgsql VOLATILE;

CREATE TABLE chat_entry (
    id UUID PRIMARY KEY DEFAULT copilot_uuidv7(),
    conversation_id TEXT NOT NULL,
    seq BIGINT NOT NULL,
    turn_id TEXT NOT NULL,
    request_id TEXT,
    entry_type TEXT NOT NULL CHECK (entry_type IN (
        'user_message', 'assistant_tool_call', 'tool_result', 'assistant_final',
        'turn_failed', 'handoff', 'mask_cursor'
    )),
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant', 'tool', 'system_event')),
    content TEXT NOT NULL DEFAULT '',
    payload_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    usage_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    fts_tsv tsvector GENERATED ALWAYS AS (
        to_tsvector('simple'::regconfig, coalesce(payload_json->>'symbol', '') || ' ' ||
                    content || ' ' || coalesce(payload_json->>'headline', ''))
    ) STORED,
    UNIQUE (conversation_id, seq)
);

CREATE UNIQUE INDEX chat_entry_conv_req_uidx ON chat_entry (conversation_id, request_id)
    WHERE request_id IS NOT NULL;
CREATE INDEX chat_entry_conv_type_seq_idx ON chat_entry (conversation_id, entry_type, seq DESC);
CREATE INDEX chat_entry_conv_turn_idx ON chat_entry (conversation_id, turn_id, seq);
CREATE INDEX chat_entry_fts_idx ON chat_entry USING gin (fts_tsv);
