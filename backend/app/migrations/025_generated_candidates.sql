-- Immutable P3 candidate bytes and exact approved context live in one DB transaction.
CREATE TABLE generated_candidates (
    id uuid PRIMARY KEY,
    project_id uuid NOT NULL,
    job_id uuid NOT NULL,
    requirement_revision_id uuid NOT NULL,
    design_revision_id uuid NOT NULL,
    environment_id uuid NOT NULL,
    approval_id uuid NOT NULL,
    approval_fingerprint text NOT NULL CHECK(approval_fingerprint ~ '^[0-9a-f]{64}$'),
    design_digest text NOT NULL CHECK(design_digest ~ '^[0-9a-f]{64}$'),
    dataset_digest text NOT NULL CHECK(dataset_digest ~ '^[0-9a-f]{64}$'),
    dataset_snapshot jsonb NOT NULL CHECK(jsonb_typeof(dataset_snapshot)='object'),
    plan_digest text NOT NULL CHECK(plan_digest ~ '^[0-9a-f]{64}$'),
    manifest jsonb NOT NULL CHECK(jsonb_typeof(manifest)='object'),
    manifest_digest text NOT NULL CHECK(manifest_digest ~ '^[0-9a-f]{64}$'),
    hpl_sha256 text NOT NULL CHECK(hpl_sha256 ~ '^[0-9a-f]{64}$'),
    hpl_bytes bytea NOT NULL CHECK(octet_length(hpl_bytes) BETWEEN 1 AND 4194304),
    created_by uuid NOT NULL REFERENCES users,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    FOREIGN KEY(project_id,job_id,requirement_revision_id)
        REFERENCES revisions(project_id,job_id,id),
    FOREIGN KEY(project_id,job_id,design_revision_id)
        REFERENCES design_revisions(project_id,job_id,id),
    FOREIGN KEY(project_id,environment_id) REFERENCES environments(project_id,id),
    FOREIGN KEY(project_id,approval_id) REFERENCES approvals(project_id,id),
    UNIQUE(project_id,id)
);
CREATE INDEX generated_candidates_job_created
    ON generated_candidates(project_id,job_id,created_at DESC);
CREATE TRIGGER generated_candidates_immutable BEFORE UPDATE OR DELETE ON generated_candidates
    FOR EACH ROW EXECUTE FUNCTION reject_immutable_change();
