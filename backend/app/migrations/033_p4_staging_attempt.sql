-- Record the one external staging attempt before any Hop process can start.
-- A crash after commit is UNKNOWN and requires manual reconciliation, not replay.
CREATE TABLE execution_staging_attempts (
    intent_id uuid PRIMARY KEY,
    project_id uuid NOT NULL,
    run_id uuid NOT NULL UNIQUE,
    bound_hpl_sha256 text NOT NULL CHECK (bound_hpl_sha256 ~ '^[0-9a-f]{64}$'),
    staging_manifest jsonb NOT NULL CHECK (jsonb_typeof(staging_manifest)='object'),
    staging_manifest_digest text NOT NULL CHECK (staging_manifest_digest ~ '^[0-9a-f]{64}$'),
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (intent_id,project_id,run_id)
        REFERENCES execution_write_intents(id,project_id,run_id)
);
CREATE TRIGGER execution_staging_attempts_immutable
    BEFORE UPDATE OR DELETE ON execution_staging_attempts
    FOR EACH ROW EXECUTE FUNCTION reject_immutable_change();
