ALTER TABLE parser_attempts ALTER COLUMN upload_id DROP NOT NULL;
ALTER TABLE parser_attempts ADD COLUMN intake_id uuid;
ALTER TABLE parser_attempts ADD CONSTRAINT parser_one_resource
    CHECK((upload_id IS NOT NULL) <> (intake_id IS NOT NULL));
ALTER TABLE parser_attempts ADD CONSTRAINT parser_intake_same_project
    FOREIGN KEY(project_id,intake_id) REFERENCES source_intakes(project_id,id);
ALTER TABLE parser_attempts ADD CONSTRAINT parser_intake_attempt_unique
    UNIQUE(project_id,intake_id,id);

CREATE TABLE intake_validations (
    intake_id uuid PRIMARY KEY,
    project_id uuid NOT NULL,
    attempt_id uuid NOT NULL UNIQUE,
    source_digest text NOT NULL,
    size_bytes bigint NOT NULL,
    valid boolean NOT NULL,
    result jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    FOREIGN KEY(project_id,intake_id,attempt_id) REFERENCES parser_attempts(project_id,intake_id,id),
    FOREIGN KEY(project_id,intake_id) REFERENCES source_intakes(project_id,id)
);
CREATE TRIGGER intake_validations_immutable BEFORE UPDATE OR DELETE ON intake_validations
    FOR EACH ROW EXECUTE FUNCTION reject_immutable_change();
