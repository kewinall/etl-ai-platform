-- A trusted host re-observes the committed final and ledger after UNKNOWN.
-- The request and the observation remain immutable; only human confirmation
-- may change the queue status after checking the still-current attempt.
ALTER TABLE audit_events ALTER COLUMN actor_id DROP NOT NULL;
CREATE TABLE execution_reconciliation_observations (
    id uuid PRIMARY KEY,
    request_id uuid NOT NULL,
    project_id uuid NOT NULL,
    run_id uuid NOT NULL,
    task_id uuid NOT NULL,
    intent_id uuid NOT NULL,
    epoch integer NOT NULL CHECK (epoch > 0),
    worker_id uuid NOT NULL,
    contract_digest text NOT NULL CHECK (contract_digest ~ '^[0-9a-f]{64}$'),
    evidence jsonb NOT NULL CHECK (jsonb_typeof(evidence)='object'),
    evidence_digest text NOT NULL CHECK (evidence_digest ~ '^[0-9a-f]{64}$'),
    observed_at timestamptz NOT NULL DEFAULT now(),
    verdict text NOT NULL CHECK (verdict='VERIFIED_COMMITTED'),
    FOREIGN KEY (request_id) REFERENCES execution_reconciliation_requests(id),
    FOREIGN KEY (project_id,task_id) REFERENCES queue_tasks(project_id,id),
    FOREIGN KEY (intent_id,project_id,run_id)
        REFERENCES execution_publication_attempts(intent_id,project_id,run_id),
    UNIQUE (project_id,id)
);
CREATE INDEX execution_reconciliation_observations_recent
    ON execution_reconciliation_observations(request_id,observed_at DESC,id DESC);
CREATE TRIGGER execution_reconciliation_observations_immutable
    BEFORE UPDATE OR DELETE ON execution_reconciliation_observations
    FOR EACH ROW EXECUTE FUNCTION reject_immutable_change();
