CREATE TABLE design_revisions (
    id uuid PRIMARY KEY,
    project_id uuid NOT NULL,
    job_id uuid NOT NULL,
    requirement_revision_id uuid NOT NULL,
    number integer NOT NULL CHECK(number>0),
    design jsonb NOT NULL CHECK(jsonb_typeof(design)='object'),
    design_digest text NOT NULL CHECK(length(design_digest)=64),
    static_preview jsonb NOT NULL CHECK(jsonb_typeof(static_preview)='object'),
    preview_digest text NOT NULL CHECK(length(preview_digest)=64),
    created_by uuid NOT NULL REFERENCES users,
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY(project_id,job_id,requirement_revision_id) REFERENCES revisions(project_id,job_id,id),
    UNIQUE(project_id,id), UNIQUE(project_id,job_id,id), UNIQUE(job_id,number)
);
ALTER TABLE jobs ADD COLUMN design_version integer NOT NULL DEFAULT 0 CHECK(design_version>=0);
ALTER TABLE jobs ADD COLUMN head_design_id uuid;
ALTER TABLE jobs ADD CONSTRAINT job_design_same_project_job
    FOREIGN KEY(project_id,id,head_design_id) REFERENCES design_revisions(project_id,job_id,id);
CREATE TABLE design_source_bindings (
    project_id uuid NOT NULL,
    job_id uuid NOT NULL,
    design_revision_id uuid NOT NULL,
    source_id uuid NOT NULL,
    source_revision_id uuid NOT NULL,
    PRIMARY KEY(design_revision_id,source_id),
    FOREIGN KEY(project_id,job_id,design_revision_id) REFERENCES design_revisions(project_id,job_id,id),
    FOREIGN KEY(project_id,job_id,source_id) REFERENCES sources(project_id,job_id,id),
    FOREIGN KEY(project_id,source_id,source_revision_id) REFERENCES source_revisions(project_id,source_id,id)
);
CREATE TRIGGER design_revisions_immutable BEFORE UPDATE OR DELETE ON design_revisions
    FOR EACH ROW EXECUTE FUNCTION reject_immutable_change();
CREATE TRIGGER design_bindings_immutable BEFORE UPDATE OR DELETE ON design_source_bindings
    FOR EACH ROW EXECUTE FUNCTION reject_immutable_change();
