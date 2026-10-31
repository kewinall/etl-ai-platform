-- An operator records the decision to investigate an UNKNOWN P4 task.
-- This request is not proof of external outcome and never releases the HOP slot.
CREATE TABLE execution_reconciliation_requests (
    id uuid PRIMARY KEY,
    project_id uuid NOT NULL,
    run_id uuid NOT NULL,
    task_id uuid NOT NULL UNIQUE,
    epoch integer NOT NULL CHECK (epoch > 0),
    worker_id uuid NOT NULL,
    requested_by uuid NOT NULL REFERENCES users,
    reason text NOT NULL CHECK (length(reason) BETWEEN 10 AND 2000
                                AND reason ~ '\S'),
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (project_id,run_id) REFERENCES execution_runs(project_id,id),
    FOREIGN KEY (project_id,task_id) REFERENCES queue_tasks(project_id,id),
    UNIQUE (project_id,id)
);
CREATE TRIGGER execution_reconciliation_requests_immutable
    BEFORE UPDATE OR DELETE ON execution_reconciliation_requests
    FOR EACH ROW EXECUTE FUNCTION reject_immutable_change();
