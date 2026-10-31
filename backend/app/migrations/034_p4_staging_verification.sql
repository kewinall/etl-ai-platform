-- An independent read-only observation is tied to the one immutable attempt.
-- It does not publish final rows or release a RUNNING/UNKNOWN queue slot.
ALTER TABLE execution_staging_attempts
    ADD CONSTRAINT execution_staging_attempts_verification_scope
    UNIQUE (intent_id,project_id,run_id);

CREATE TABLE execution_staging_verifications (
    intent_id uuid PRIMARY KEY,
    project_id uuid NOT NULL,
    run_id uuid NOT NULL UNIQUE,
    task_id uuid NOT NULL,
    epoch integer NOT NULL CHECK (epoch > 0),
    worker_id uuid NOT NULL,
    staging_manifest_digest text NOT NULL
        CHECK (staging_manifest_digest ~ '^[0-9a-f]{64}$'),
    bound_hpl_sha256 text NOT NULL CHECK (bound_hpl_sha256 ~ '^[0-9a-f]{64}$'),
    verifier_profile text NOT NULL CHECK (verifier_profile ~ '^[A-Z0-9_]{1,64}$'),
    verifier_image_sha256 text NOT NULL
        CHECK (verifier_image_sha256 ~ '^[0-9a-f]{64}$'),
    verifier_program_sha256 text NOT NULL
        CHECK (verifier_program_sha256 ~ '^[0-9a-f]{64}$'),
    hop_output_rows bigint NOT NULL CHECK (hop_output_rows >= 0),
    verifier_rows bigint NOT NULL CHECK (verifier_rows >= 0),
    verdict text NOT NULL CHECK (verdict = 'PASS'),
    evidence jsonb NOT NULL CHECK (jsonb_typeof(evidence) = 'object'),
    evidence_digest text NOT NULL CHECK (evidence_digest ~ '^[0-9a-f]{64}$'),
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (intent_id,project_id,run_id)
        REFERENCES execution_staging_attempts(intent_id,project_id,run_id),
    FOREIGN KEY (project_id,task_id) REFERENCES queue_tasks(project_id,id)
);
CREATE TRIGGER execution_staging_verifications_immutable
    BEFORE UPDATE OR DELETE ON execution_staging_verifications
    FOR EACH ROW EXECUTE FUNCTION reject_immutable_change();
