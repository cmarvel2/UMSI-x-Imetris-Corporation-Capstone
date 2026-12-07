-- Preserve existing member/coverage links while changing the internal key type.
ALTER TABLE member_data ADD COLUMN member_uuid UUID NOT NULL DEFAULT gen_random_uuid();
ALTER TABLE coverage_data ADD COLUMN member_uuid UUID;
UPDATE coverage_data c SET member_uuid = m.member_uuid
FROM member_data m WHERE m.member_id = c.member_id;

ALTER TABLE coverage_data DROP COLUMN member_id;
ALTER TABLE member_data DROP COLUMN member_id;
ALTER TABLE member_data RENAME COLUMN member_uuid TO member_id;
ALTER TABLE coverage_data RENAME COLUMN member_uuid TO member_id;
ALTER TABLE member_data ADD PRIMARY KEY (member_id),
    DROP CONSTRAINT member_data_edi_member_key,
    ADD COLUMN id_qualifier TEXT,
    ADD COLUMN id_namespace TEXT,
    ADD CONSTRAINT member_namespace_pair CHECK ((id_namespace IS NULL) = (id_qualifier IS NULL)),
    ADD CONSTRAINT member_external_key UNIQUE NULLS NOT DISTINCT (edi_member_id, id_qualifier, id_namespace);
-- V6 did not record the issuer. Existing identities can be backfilled from verified sources.
ALTER TABLE member_data ADD CONSTRAINT member_known_namespace
    CHECK (id_namespace IS NOT NULL AND id_qualifier IS NOT NULL) NOT VALID;

ALTER TABLE coverage_data ALTER COLUMN member_id SET NOT NULL,
    ADD FOREIGN KEY (member_id) REFERENCES member_data,
    ALTER COLUMN plan_id DROP NOT NULL,
    ALTER COLUMN policy_id DROP NOT NULL,
    ADD CONSTRAINT coverage_interval CHECK (coverage_end_date >= coverage_start_date),
    ADD CONSTRAINT coverage_identity CHECK (
        (plan_id IS NOT NULL AND policy_id IS NOT NULL) OR
        (coverage_type IS NOT NULL AND plan_description IS NOT NULL)
    ),
    DROP COLUMN is_active;

CREATE UNIQUE INDEX coverage_identity_key ON coverage_data (
    member_id, plan_id, policy_id,
    (CASE WHEN plan_id IS NULL OR policy_id IS NULL THEN coverage_type END),
    (CASE WHEN plan_id IS NULL OR policy_id IS NULL THEN plan_description END)
) NULLS NOT DISTINCT;

CREATE VIEW coverage_with_status AS
SELECT c.*, CASE
    WHEN coverage_end_date < CURRENT_DATE THEN FALSE
    ELSE coverage_start_date <= CURRENT_DATE
END AS is_active
FROM coverage_data c;

ALTER TABLE processed_edi_files RENAME COLUMN loaded_at TO processed_at;
ALTER TABLE processed_edi_files ADD COLUMN source_file TEXT;
ALTER TABLE transaction_data ADD COLUMN delivery_id UUID REFERENCES processed_edi_files;
ALTER TABLE quarantine_table ADD COLUMN delivery_id UUID UNIQUE REFERENCES processed_edi_files;
