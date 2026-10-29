CREATE TABLE sources (
    id uuid PRIMARY KEY,
    project_id uuid NOT NULL,
    job_id uuid NOT NULL,
    version integer NOT NULL DEFAULT 0 CHECK(version>=0),
    head_revision_id uuid,
    created_by uuid NOT NULL REFERENCES users,
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY(project_id,job_id) REFERENCES jobs(project_id,id),
    UNIQUE(project_id,id), UNIQUE(project_id,job_id,id)
);
CREATE TABLE source_revisions (
    id uuid PRIMARY KEY,
    project_id uuid NOT NULL,
    job_id uuid NOT NULL,
    source_id uuid NOT NULL,
    number integer NOT NULL CHECK(number>0),
    contract jsonb NOT NULL CHECK(jsonb_typeof(contract)='object'),
    digest text NOT NULL CHECK(length(digest)=64),
    created_by uuid NOT NULL REFERENCES users,
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY(project_id,job_id,source_id) REFERENCES sources(project_id,job_id,id),
    UNIQUE(project_id,id), UNIQUE(project_id,source_id,id), UNIQUE(source_id,number)
);
ALTER TABLE sources ADD CONSTRAINT source_head_same_project_source
    FOREIGN KEY(project_id,id,head_revision_id) REFERENCES source_revisions(project_id,source_id,id);
CREATE TRIGGER source_revisions_immutable BEFORE UPDATE OR DELETE ON source_revisions
    FOR EACH ROW EXECUTE FUNCTION reject_immutable_change();
CREATE INDEX sources_job ON sources(project_id,job_id);
