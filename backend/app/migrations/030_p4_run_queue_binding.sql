-- Every P4 task names one immutable Run and inherits its complete scope.
ALTER TABLE execution_runs ADD CONSTRAINT execution_runs_queue_scope UNIQUE
    (project_id,id,job_id,revision_id,environment_id,connection_id,requested_by);
ALTER TABLE queue_tasks ADD COLUMN run_id uuid UNIQUE;
ALTER TABLE queue_tasks ADD CONSTRAINT queue_tasks_p4_run_scope
    FOREIGN KEY (project_id,run_id,job_id,revision_id,environment_id,connection_id,created_by)
    REFERENCES execution_runs
        (project_id,id,job_id,revision_id,environment_id,connection_id,requested_by);
ALTER TABLE queue_tasks DROP CONSTRAINT queue_tasks_p4_connection_shape;
ALTER TABLE queue_tasks ADD CONSTRAINT queue_tasks_p4_run_shape
    CHECK ((purpose='P4_EXECUTION' AND kind='HOP' AND connection_id IS NOT NULL AND run_id IS NOT NULL)
        OR (purpose<>'P4_EXECUTION' AND connection_id IS NULL AND run_id IS NULL));
