CREATE TABLE ai_proposal_attempts (
    task_id uuid NOT NULL REFERENCES ai_proposal_inputs(task_id),
    epoch integer NOT NULL CHECK (epoch > 0),
    worker_id uuid NOT NULL,
    input_digest text NOT NULL CHECK (input_digest ~ '^[0-9a-f]{64}$'),
    model text NOT NULL,
    started_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (task_id,epoch)
);
CREATE TRIGGER ai_proposal_attempts_immutable BEFORE UPDATE OR DELETE ON ai_proposal_attempts
    FOR EACH ROW EXECUTE FUNCTION reject_immutable_change();

CREATE TABLE ai_proposal_results (
    task_id uuid PRIMARY KEY,
    epoch integer NOT NULL,
    input_digest text NOT NULL CHECK (input_digest ~ '^[0-9a-f]{64}$'),
    proposal_digest text NOT NULL CHECK (proposal_digest ~ '^[0-9a-f]{64}$'),
    proposal jsonb NOT NULL,
    usage jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (task_id,epoch) REFERENCES ai_proposal_attempts(task_id,epoch)
);
CREATE TRIGGER ai_proposal_results_immutable BEFORE UPDATE OR DELETE ON ai_proposal_results
    FOR EACH ROW EXECUTE FUNCTION reject_immutable_change();

CREATE TABLE ai_proposal_failures (
    task_id uuid PRIMARY KEY,
    epoch integer NOT NULL,
    code text NOT NULL CHECK (code ~ '^[A-Z0-9_]{1,64}$'),
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (task_id,epoch) REFERENCES ai_proposal_attempts(task_id,epoch)
);
CREATE TRIGGER ai_proposal_failures_immutable BEFORE UPDATE OR DELETE ON ai_proposal_failures
    FOR EACH ROW EXECUTE FUNCTION reject_immutable_change();
