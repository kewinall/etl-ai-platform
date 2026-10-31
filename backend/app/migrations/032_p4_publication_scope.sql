-- A consumed grant reserves one physical destination and business batch.
-- Aliases, projects, jobs and revisions cannot bypass this canonical scope.
ALTER TABLE execution_write_intents ADD CONSTRAINT execution_write_intents_plan_scope
    UNIQUE (id,project_id,run_id);
CREATE TABLE execution_publication_plans (
    intent_id uuid PRIMARY KEY,
    project_id uuid NOT NULL,
    run_id uuid NOT NULL UNIQUE,
    candidate_id uuid NOT NULL,
    environment_id uuid NOT NULL,
    connection_id uuid NOT NULL,
    scope_digest text NOT NULL UNIQUE CHECK (scope_digest ~ '^[0-9a-f]{64}$'),
    snapshot jsonb NOT NULL CHECK (jsonb_typeof(snapshot)='object'),
    snapshot_digest text NOT NULL CHECK (snapshot_digest ~ '^[0-9a-f]{64}$'),
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (intent_id,project_id,run_id)
        REFERENCES execution_write_intents(id,project_id,run_id),
    FOREIGN KEY (project_id,candidate_id) REFERENCES generated_candidates(project_id,id),
    FOREIGN KEY (project_id,environment_id,connection_id)
        REFERENCES environment_connections(project_id,environment_id,id)
);
CREATE TRIGGER execution_publication_plans_immutable
    BEFORE UPDATE OR DELETE ON execution_publication_plans
    FOR EACH ROW EXECUTE FUNCTION reject_immutable_change();
