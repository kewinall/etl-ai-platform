CREATE TABLE parser_projects (
    project_id uuid PRIMARY KEY REFERENCES projects,
    last_dispatch bigint NOT NULL DEFAULT 0
);
CREATE TABLE parser_attempts (
    id uuid PRIMARY KEY,
    project_id uuid NOT NULL,
    upload_id uuid NOT NULL,
    epoch bigint GENERATED ALWAYS AS IDENTITY UNIQUE,
    worker_id uuid NOT NULL,
    lease_token uuid NOT NULL,
    created_by uuid NOT NULL REFERENCES users,
    status text NOT NULL CHECK(status IN ('RUNNING','UNKNOWN','COMPLETED','ABANDONED')),
    error_code text,
    started_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    heartbeat_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    finished_at timestamptz,
    FOREIGN KEY(project_id,upload_id) REFERENCES source_uploads(project_id,id),
    UNIQUE(project_id,upload_id,id)
);
CREATE UNIQUE INDEX parser_global_slot ON parser_attempts((true)) WHERE status IN ('RUNNING','UNKNOWN');
ALTER TABLE source_uploads ADD CONSTRAINT upload_validation_binding
    UNIQUE(project_id,id,contract_revision_id,expected_digest,expected_bytes);
CREATE TABLE source_validations (
    upload_id uuid PRIMARY KEY,
    project_id uuid NOT NULL,
    attempt_id uuid NOT NULL UNIQUE,
    contract_revision_id uuid NOT NULL,
    source_digest text NOT NULL,
    size_bytes bigint NOT NULL,
    valid boolean NOT NULL,
    result jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    FOREIGN KEY(project_id,upload_id,attempt_id) REFERENCES parser_attempts(project_id,upload_id,id),
    FOREIGN KEY(project_id,upload_id,contract_revision_id,source_digest,size_bytes)
        REFERENCES source_uploads(project_id,id,contract_revision_id,expected_digest,expected_bytes)
);
CREATE TRIGGER source_validations_immutable BEFORE UPDATE OR DELETE ON source_validations
    FOR EACH ROW EXECUTE FUNCTION reject_immutable_change();
