ALTER TABLE queue_tasks ADD COLUMN connection_id uuid;
ALTER TABLE queue_tasks DROP CONSTRAINT queue_tasks_purpose_check;
ALTER TABLE queue_tasks ADD CONSTRAINT queue_tasks_purpose_check
    CHECK (purpose IN ('CONTROLLED_TEST','AI_PROPOSAL','P4_EXECUTION'));
ALTER TABLE queue_tasks ADD CONSTRAINT queue_tasks_p4_connection_scope
    FOREIGN KEY (project_id,environment_id,connection_id)
    REFERENCES environment_connections(project_id,environment_id,id);
ALTER TABLE queue_tasks ADD CONSTRAINT queue_tasks_p4_connection_shape
    CHECK ((purpose='P4_EXECUTION' AND kind='HOP' AND connection_id IS NOT NULL)
        OR (purpose<>'P4_EXECUTION' AND connection_id IS NULL));
