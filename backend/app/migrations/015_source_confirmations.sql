CREATE TABLE source_confirmations (
    id uuid PRIMARY KEY,
    project_id uuid NOT NULL,
    job_id uuid NOT NULL,
    source_id uuid NOT NULL,
    contract_revision_id uuid NOT NULL,
    upload_id uuid NOT NULL,
    fingerprint text NOT NULL CHECK(fingerprint ~ '^[0-9a-f]{64}$'),
    snapshot jsonb NOT NULL CHECK(jsonb_typeof(snapshot)='object'),
    confirmed_by uuid NOT NULL REFERENCES users,
    confirmer_person_id uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    FOREIGN KEY(project_id,job_id,source_id) REFERENCES sources(project_id,job_id,id),
    FOREIGN KEY(project_id,source_id,contract_revision_id) REFERENCES source_revisions(project_id,source_id,id),
    FOREIGN KEY(project_id,upload_id) REFERENCES source_uploads(project_id,id),
    FOREIGN KEY(upload_id) REFERENCES source_validations(upload_id),
    UNIQUE(project_id,upload_id), UNIQUE(project_id,id)
);
CREATE TRIGGER source_confirmations_immutable BEFORE UPDATE OR DELETE ON source_confirmations
    FOR EACH ROW EXECUTE FUNCTION reject_immutable_change();
