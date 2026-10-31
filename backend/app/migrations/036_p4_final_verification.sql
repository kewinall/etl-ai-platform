-- Preserve one independent final/ledger observation for the immutable attempt.
-- A PASS observation is evidence, not automatic queue release or replay approval.
ALTER TABLE execution_publication_attempts
    ADD CONSTRAINT execution_publication_attempts_verification_scope
    UNIQUE (intent_id,project_id,run_id);

CREATE TABLE execution_final_verifications (
    intent_id uuid PRIMARY KEY,
    project_id uuid NOT NULL,
    run_id uuid NOT NULL UNIQUE,
    task_id uuid NOT NULL,
    epoch integer NOT NULL CHECK (epoch > 0),
    worker_id uuid NOT NULL,
    contract_digest text NOT NULL CHECK (contract_digest ~ '^[0-9a-f]{64}$'),
    verifier_profile text NOT NULL CHECK (verifier_profile='P4_RUN_SYNTHETIC_V1'),
    verifier_image_sha256 text NOT NULL CHECK (verifier_image_sha256 ~ '^[0-9a-f]{64}$'),
    verifier_program_sha256 text NOT NULL CHECK (verifier_program_sha256 ~ '^[0-9a-f]{64}$'),
    final_rows bigint NOT NULL CHECK (final_rows=1),
    ledger_rows bigint NOT NULL CHECK (ledger_rows=1),
    writer_ack text NOT NULL CHECK (writer_ack IN ('COMMIT_ACKNOWLEDGED','UNKNOWN')),
    verdict text NOT NULL CHECK (verdict='PASS'),
    external_result text NOT NULL DEFAULT 'UNKNOWN' CHECK (external_result='UNKNOWN'),
    evidence jsonb NOT NULL CHECK (jsonb_typeof(evidence)='object'),
    evidence_digest text NOT NULL CHECK (evidence_digest ~ '^[0-9a-f]{64}$'),
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (intent_id,project_id,run_id)
        REFERENCES execution_publication_attempts(intent_id,project_id,run_id),
    FOREIGN KEY (project_id,task_id) REFERENCES queue_tasks(project_id,id)
);
CREATE TRIGGER execution_final_verifications_immutable
    BEFORE UPDATE OR DELETE ON execution_final_verifications
    FOR EACH ROW EXECUTE FUNCTION reject_immutable_change();
