ALTER TABLE member_data
    ALTER COLUMN edi_member_id SET NOT NULL,
    ADD CONSTRAINT member_data_edi_member_key UNIQUE (edi_member_id);

ALTER TABLE coverage_data
    ADD COLUMN plan_id TEXT NOT NULL,
    ADD COLUMN policy_id TEXT NOT NULL,
    ADD CONSTRAINT coverage_data_member_plan_policy_key UNIQUE (member_id, plan_id, policy_id);
