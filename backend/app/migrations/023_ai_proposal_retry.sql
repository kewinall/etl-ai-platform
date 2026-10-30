ALTER TABLE ai_proposal_inputs
    ADD COLUMN retry_of uuid,
    ADD COLUMN retry_generation integer NOT NULL DEFAULT 0
        CHECK (retry_generation BETWEEN 0 AND 2),
    ADD CONSTRAINT ai_proposal_retry_pair CHECK (
        (retry_of IS NULL AND retry_generation = 0) OR
        (retry_of IS NOT NULL AND retry_generation > 0)),
    ADD CONSTRAINT ai_proposal_retry_once UNIQUE (retry_of),
    ADD CONSTRAINT ai_proposal_project_task_unique UNIQUE (project_id,task_id),
    ADD CONSTRAINT ai_proposal_retry_project_fk FOREIGN KEY (project_id,retry_of)
        REFERENCES ai_proposal_inputs(project_id,task_id);
