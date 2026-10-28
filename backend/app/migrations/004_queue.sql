CREATE TABLE queue_control (
    singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton),
    paused boolean NOT NULL DEFAULT false,
    dispatch_sequence bigint NOT NULL DEFAULT 0
);
INSERT INTO queue_control(singleton) VALUES (true);
CREATE TABLE project_queue_limits (
    project_id uuid PRIMARY KEY REFERENCES projects,
    max_pending integer NOT NULL DEFAULT 20 CHECK(max_pending BETWEEN 1 AND 100),
    last_dispatch bigint NOT NULL DEFAULT 0
);
CREATE TABLE queue_tasks (
    id uuid PRIMARY KEY,
    sequence bigint GENERATED ALWAYS AS IDENTITY UNIQUE,
    project_id uuid NOT NULL,
    job_id uuid NOT NULL,
    revision_id uuid NOT NULL,
    environment_id uuid NOT NULL,
    created_by uuid NOT NULL REFERENCES users,
    kind text NOT NULL CHECK(kind IN ('AI','HOP')),
    purpose text NOT NULL CHECK(purpose='CONTROLLED_TEST'),
    status text NOT NULL DEFAULT 'QUEUED' CHECK(status IN ('QUEUED','RUNNING','UNKNOWN','SUCCEEDED','FAILED','CANCELLED')),
    epoch integer NOT NULL DEFAULT 0,
    worker_id uuid,
    lease_digest text,
    heartbeat_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    started_at timestamptz,
    finished_at timestamptz,
    reconciliation text,
    FOREIGN KEY(project_id,job_id,revision_id) REFERENCES revisions(project_id,job_id,id),
    FOREIGN KEY(project_id,environment_id) REFERENCES environments(project_id,id),
    UNIQUE(project_id,id)
);
CREATE UNIQUE INDEX queue_global_slot ON queue_tasks(kind) WHERE status IN ('RUNNING','UNKNOWN');
CREATE INDEX queue_fifo ON queue_tasks(project_id,sequence) WHERE status='QUEUED';
CREATE TABLE controlled_results (
    task_id uuid PRIMARY KEY REFERENCES queue_tasks,
    epoch integer NOT NULL,
    result jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER controlled_results_immutable BEFORE UPDATE OR DELETE ON controlled_results
    FOR EACH ROW EXECUTE FUNCTION reject_immutable_change();
