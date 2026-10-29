ALTER TABLE oracle_confirmations ADD CONSTRAINT oracle_confirmation_binding
    UNIQUE(project_id,job_id,testset_revision_id,environment_id,id);
CREATE TABLE evaluation_receipts (
    id uuid PRIMARY KEY,
    project_id uuid NOT NULL,
    job_id uuid NOT NULL,
    testset_revision_id uuid NOT NULL,
    environment_id uuid NOT NULL,
    oracle_confirmation_id uuid NOT NULL,
    status text NOT NULL CHECK(status IN ('PASS','FAIL','ERROR')),
    snapshot jsonb NOT NULL CHECK(jsonb_typeof(snapshot)='object'),
    input_digest text NOT NULL CHECK(length(input_digest)=64),
    evaluator_digest text NOT NULL CHECK(length(evaluator_digest)=64),
    result jsonb NOT NULL CHECK(jsonb_typeof(result)='object'),
    digest text NOT NULL CHECK(length(digest)=64),
    created_by uuid NOT NULL REFERENCES users,
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY(project_id,job_id,testset_revision_id,environment_id,oracle_confirmation_id)
        REFERENCES oracle_confirmations(project_id,job_id,testset_revision_id,environment_id,id),
    UNIQUE(project_id,job_id,id)
);
CREATE TRIGGER evaluation_receipts_immutable BEFORE UPDATE OR DELETE ON evaluation_receipts
    FOR EACH ROW EXECUTE FUNCTION reject_immutable_change();
