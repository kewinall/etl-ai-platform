-- An S4 approval may authorize one immutable trial Run and one short-lived grant.
-- The grant has no writer binding yet; P4-04 must consume it at the write boundary.
CREATE TABLE execution_runs (
    id uuid PRIMARY KEY,
    project_id uuid NOT NULL,
    job_id uuid NOT NULL,
    revision_id uuid NOT NULL,
    environment_id uuid NOT NULL,
    approval_id uuid NOT NULL UNIQUE,
    candidate_id uuid NOT NULL,
    evaluation_receipt_id uuid NOT NULL,
    connection_id uuid NOT NULL,
    requested_by uuid NOT NULL REFERENCES users,
    mode text NOT NULL CHECK (mode='TRIAL'),
    snapshot jsonb NOT NULL CHECK (jsonb_typeof(snapshot)='object'),
    fingerprint text NOT NULL CHECK (fingerprint ~ '^[0-9a-f]{64}$'),
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (project_id,job_id,revision_id) REFERENCES revisions(project_id,job_id,id),
    FOREIGN KEY (project_id,environment_id) REFERENCES environments(project_id,id),
    FOREIGN KEY (project_id,approval_id) REFERENCES approvals(project_id,id),
    FOREIGN KEY (project_id,candidate_id) REFERENCES generated_candidates(project_id,id),
    FOREIGN KEY (project_id,job_id,evaluation_receipt_id)
        REFERENCES evaluation_receipts(project_id,job_id,id),
    FOREIGN KEY (project_id,environment_id,connection_id)
        REFERENCES environment_connections(project_id,environment_id,id),
    UNIQUE (project_id,id)
);
CREATE INDEX execution_runs_project_created
    ON execution_runs(project_id,created_at DESC);
CREATE TRIGGER execution_runs_immutable BEFORE UPDATE OR DELETE ON execution_runs
    FOR EACH ROW EXECUTE FUNCTION reject_immutable_change();

CREATE TABLE execution_grants (
    run_id uuid PRIMARY KEY REFERENCES execution_runs,
    state text NOT NULL DEFAULT 'ISSUED' CHECK (state IN ('ISSUED','CONSUMED','REVOKED')),
    issued_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL,
    consumed_at timestamptz,
    task_id uuid UNIQUE REFERENCES queue_tasks,
    epoch integer CHECK (epoch > 0),
    CHECK (expires_at > issued_at AND expires_at <= issued_at + interval '15 minutes'),
    CHECK ((state='CONSUMED' AND consumed_at IS NOT NULL AND task_id IS NOT NULL AND epoch IS NOT NULL)
        OR (state IN ('ISSUED','REVOKED') AND consumed_at IS NULL AND task_id IS NULL AND epoch IS NULL))
);
CREATE FUNCTION execution_grant_monotonic() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP='DELETE' THEN
        RAISE EXCEPTION 'execution grant cannot be deleted';
    END IF;
    IF OLD.state <> 'ISSUED' OR NEW.state NOT IN ('CONSUMED','REVOKED')
        OR NEW.run_id <> OLD.run_id OR NEW.issued_at <> OLD.issued_at
        OR NEW.expires_at <> OLD.expires_at THEN
        RAISE EXCEPTION 'execution grant cannot be reset or rewritten';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER execution_grants_monotonic BEFORE UPDATE OR DELETE ON execution_grants
    FOR EACH ROW EXECUTE FUNCTION execution_grant_monotonic();
