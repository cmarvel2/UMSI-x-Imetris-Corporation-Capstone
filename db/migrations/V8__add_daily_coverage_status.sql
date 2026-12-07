ALTER TABLE coverage_data
    ADD COLUMN status TEXT CHECK (status IN ('ACTIVE', 'INACTIVE'));

SET LOCAL TIME ZONE 'UTC';

UPDATE coverage_data
SET status = CASE
    WHEN coverage_end_date < CURRENT_DATE THEN 'INACTIVE'
    WHEN coverage_start_date <= CURRENT_DATE THEN 'ACTIVE'
END
WHERE coverage_end_date < CURRENT_DATE OR coverage_start_date <= CURRENT_DATE;
