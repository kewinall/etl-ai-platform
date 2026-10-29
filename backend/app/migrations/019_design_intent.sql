CREATE TABLE design_intent_confirmations (
    id uuid PRIMARY KEY,
    project_id uuid NOT NULL,
    job_id uuid NOT NULL,
    design_revision_id uuid NOT NULL,
    design_digest text NOT NULL CHECK(length(design_digest)=64),
    intent jsonb NOT NULL CHECK(jsonb_typeof(intent)='object'),
    intent_digest text NOT NULL CHECK(length(intent_digest)=64),
    confirmed_by uuid NOT NULL REFERENCES users,
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY(project_id,job_id,design_revision_id) REFERENCES design_revisions(project_id,job_id,id),
    UNIQUE(design_revision_id), UNIQUE(project_id,job_id,design_revision_id)
);
CREATE TRIGGER design_intent_immutable BEFORE UPDATE OR DELETE ON design_intent_confirmations
    FOR EACH ROW EXECUTE FUNCTION reject_immutable_change();
