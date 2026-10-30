ALTER TABLE queue_tasks DROP CONSTRAINT queue_tasks_status_check;
ALTER TABLE queue_tasks ADD CONSTRAINT queue_tasks_status_check
    CHECK (status IN ('QUEUED','RUNNING','UNKNOWN','SUCCEEDED','FAILED',
                     'CANCELLED','PAUSED_AUTH_OR_QUOTA'));
