ALTER TABLE source_intakes ADD CONSTRAINT intake_project_job_id_unique UNIQUE(project_id,job_id,id);
ALTER TABLE source_uploads ADD COLUMN intake_id uuid;
ALTER TABLE source_uploads ADD CONSTRAINT adopted_intake_same_job
    FOREIGN KEY(project_id,job_id,intake_id) REFERENCES source_intakes(project_id,job_id,id);
ALTER TABLE source_uploads ADD CONSTRAINT adopted_intake_unique UNIQUE(intake_id);
ALTER TABLE source_uploads ADD CONSTRAINT adopted_intake_sealed
    CHECK(intake_id IS NULL OR (original_id IS NOT NULL AND received_bytes=expected_bytes));
