-- One durable, immutable PostgreSQL intent is committed with grant consumption.
-- The external Vertica transaction is deliberately separate and remains UNKNOWN
-- until a later independent verifier establishes its result.
ALTER TABLE execution_grants ADD CONSTRAINT execution_grants_consumption_scope
    UNIQUE (run_id,task_id,epoch);
CREATE TABLE execution_write_intents (
    id uuid PRIMARY KEY,
    project_id uuid NOT NULL,
    run_id uuid NOT NULL UNIQUE,
    task_id uuid NOT NULL UNIQUE,
    epoch integer NOT NULL CHECK (epoch > 0),
    worker_id uuid NOT NULL,
    run_fingerprint text NOT NULL CHECK (run_fingerprint ~ '^[0-9a-f]{64}$'),
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (project_id,run_id) REFERENCES execution_runs(project_id,id),
    FOREIGN KEY (project_id,task_id) REFERENCES queue_tasks(project_id,id),
    FOREIGN KEY (run_id,task_id,epoch)
        REFERENCES execution_grants(run_id,task_id,epoch)
);
CREATE TRIGGER execution_write_intents_immutable
    BEFORE UPDATE OR DELETE ON execution_write_intents
    FOR EACH ROW EXECUTE FUNCTION reject_immutable_change();
