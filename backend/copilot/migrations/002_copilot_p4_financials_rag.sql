ALTER TABLE financial_metric_snapshot
    ADD COLUMN operating_cost NUMERIC(20, 6),
    ADD COLUMN equity NUMERIC(20, 6),
    ADD COLUMN pe_ttm NUMERIC(20, 6),
    ADD COLUMN pb NUMERIC(20, 6),
    ADD COLUMN source_name TEXT NOT NULL DEFAULT '公开财报';

ALTER TABLE announcement_chunk
    ADD COLUMN source_name TEXT NOT NULL DEFAULT '公开公告',
    ADD COLUMN has_table BOOLEAN;
