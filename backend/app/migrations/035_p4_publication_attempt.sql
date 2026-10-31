-- Record the only possible external final/ledger attempt before JDBC starts.
-- An interrupted caller remains UNKNOWN. A later independent observation must
-- be appended separately; this row can never be reset for automatic replay.
CREATE TABLE execution_publication_attempts (
    intent_id uuid PRIMARY KEY REFERENCES execution_staging_verifications(intent_id),
    project_id uuid NOT NULL,
    run_id uuid NOT NULL UNIQUE,
    task_id uuid NOT NULL UNIQUE,
    epoch integer NOT NULL CHECK (epoch > 0),
    worker_id uuid NOT NULL,
    scope_digest text NOT NULL UNIQUE CHECK (scope_digest ~ '^[0-9a-f]{64}$'),
    contract jsonb NOT NULL CHECK (jsonb_typeof(contract)='object'),
    contract_digest text NOT NULL CHECK (contract_digest ~ '^[0-9a-f]{64}$'),
    expected_rows bigint NOT NULL CHECK (expected_rows > 0),
    external_result text NOT NULL DEFAULT 'UNKNOWN' CHECK (external_result='UNKNOWN'),
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (intent_id,project_id,run_id)
        REFERENCES execution_write_intents(id,project_id,run_id),
    FOREIGN KEY (project_id,task_id) REFERENCES queue_tasks(project_id,id)
);
CREATE TRIGGER execution_publication_attempts_immutable
    BEFORE UPDATE OR DELETE ON execution_publication_attempts
    FOR EACH ROW EXECUTE FUNCTION reject_immutable_change();
