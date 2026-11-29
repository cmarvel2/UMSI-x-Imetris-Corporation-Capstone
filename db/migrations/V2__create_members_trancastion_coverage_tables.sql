CREATE TABLE IF NOT EXISTS transaction_data(
    transaction_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    transaction_index INT,
    source_file TEXT,
    isa_control TEXT,
    gs_control TEXT,
    st_control TEXT,
    batch_reference TEXT,
    file_effective_date DATE

);

CREATE TABLE IF NOT EXISTS member_data (
    transaction_id BIGINT NOT NULL REFERENCES transaction_data (transaction_id),
    member_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    subscriber_id TEXT,
    edi_member_id TEXT,
    first_name TEXT,
    last_name TEXT,
    is_subscriber BOOLEAN,
    relationship_code TEXT,
    maintenance_type TEXT


);

CREATE TABLE IF NOT EXISTS coverage_data (
    member_id BIGINT NOT NULL REFERENCES member_data (member_id),
    coverage_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    maintenance_type TEXT,
    coverage_type TEXT,
    plan_description TEXT,
    coverage_tier TEXT,
    coverage_start_date DATE,
    coverage_end_date DATE
);
