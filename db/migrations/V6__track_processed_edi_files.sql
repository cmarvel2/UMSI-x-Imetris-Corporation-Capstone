CREATE TABLE processed_edi_files (
    delivery_id UUID PRIMARY KEY,
    loaded_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
