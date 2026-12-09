ALTER TABLE transaction_data
    ADD COLUMN receiver_id TEXT,
    ADD COLUMN group_sender_id TEXT,
    ADD COLUMN group_receiver_id TEXT,
    ADD COLUMN file_creation_date DATE,
    ADD COLUMN file_creation_time TEXT,
    ADD COLUMN sponsor_name TEXT,
    ADD COLUMN sponsor_id_qualifier TEXT,
    ADD COLUMN sponsor_id TEXT,
    ADD COLUMN payer_name TEXT,
    ADD COLUMN payer_id_qualifier TEXT,
    ADD COLUMN payer_id TEXT;

ALTER TABLE member_data
    ADD COLUMN maintenance_reason_code TEXT,
    ADD COLUMN benefit_status_code TEXT,
    ADD COLUMN employment_status_code TEXT,
    ADD COLUMN employment_start_date DATE,
    ADD COLUMN phone_number TEXT,
    ADD COLUMN birth_date DATE,
    ADD COLUMN sex_code TEXT;
