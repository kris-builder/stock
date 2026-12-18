CREATE TABLE chat_entry (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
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
