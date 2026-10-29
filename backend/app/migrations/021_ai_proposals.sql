ALTER TABLE queue_tasks DROP CONSTRAINT queue_tasks_purpose_check;
ALTER TABLE queue_tasks ADD CONSTRAINT queue_tasks_purpose_check
    CHECK (purpose IN ('CONTROLLED_TEST','AI_PROPOSAL'));

CREATE TABLE ai_proposal_inputs (
    task_id uuid PRIMARY KEY REFERENCES queue_tasks(id),
    project_id uuid NOT NULL,
    job_id uuid NOT NULL,
    revision_id uuid NOT NULL,
    created_by uuid NOT NULL REFERENCES users,
    input_digest text NOT NULL CHECK (input_digest ~ '^[0-9a-f]{64}$'),
    model text NOT NULL CHECK (model ~ '^[A-Za-z0-9._-]{1,80}$'),
    snapshot jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (project_id,task_id) REFERENCES queue_tasks(project_id,id),
    FOREIGN KEY (project_id,job_id,revision_id) REFERENCES revisions(project_id,job_id,id)
);
CREATE TRIGGER ai_proposal_inputs_immutable BEFORE UPDATE OR DELETE ON ai_proposal_inputs
    FOR EACH ROW EXECUTE FUNCTION reject_immutable_change();
