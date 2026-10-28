CREATE TABLE users (
    id uuid PRIMARY KEY,
    person_id uuid NOT NULL,
    username text UNIQUE NOT NULL,
    password_hash text,
    active boolean NOT NULL DEFAULT true,
    is_admin boolean NOT NULL DEFAULT false,
    auth_version integer NOT NULL DEFAULT 1,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE projects (
    id uuid PRIMARY KEY,
    name text NOT NULL CHECK (length(name) BETWEEN 1 AND 200),
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE memberships (
    project_id uuid NOT NULL REFERENCES projects,
    user_id uuid NOT NULL REFERENCES users,
    roles text[] NOT NULL,
    PRIMARY KEY(project_id,user_id)
);
CREATE TABLE environments (
    id uuid PRIMARY KEY,
    project_id uuid NOT NULL REFERENCES projects,
    name text NOT NULL,
    mode text NOT NULL CHECK (mode IN ('TRIAL','PRODUCTION')),
    UNIQUE(project_id,id), UNIQUE(project_id,name)
);
CREATE TABLE jobs (
    id uuid PRIMARY KEY,
    project_id uuid NOT NULL REFERENCES projects,
    name text NOT NULL,
    created_by uuid NOT NULL REFERENCES users,
    version integer NOT NULL DEFAULT 0,
    head_revision_id uuid,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(project_id,id)
);
CREATE TABLE revisions (
    id uuid PRIMARY KEY,
    project_id uuid NOT NULL,
    job_id uuid NOT NULL,
    number integer NOT NULL,
    spec jsonb NOT NULL,
    digest text NOT NULL CHECK (length(digest)=64),
    created_by uuid NOT NULL REFERENCES users,
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY(project_id,job_id) REFERENCES jobs(project_id,id),
    UNIQUE(project_id,id), UNIQUE(project_id,job_id,id), UNIQUE(job_id,number)
);
ALTER TABLE jobs ADD CONSTRAINT job_head_same_project_job
    FOREIGN KEY(project_id,id,head_revision_id) REFERENCES revisions(project_id,job_id,id);
CREATE TABLE artifacts (
    id uuid PRIMARY KEY,
    project_id uuid NOT NULL,
    revision_id uuid NOT NULL,
    filename text NOT NULL,
    media_type text NOT NULL,
    digest text NOT NULL CHECK(length(digest)=64),
    size_bytes bigint NOT NULL CHECK(size_bytes>=0),
    created_by uuid NOT NULL REFERENCES users,
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY(project_id,revision_id) REFERENCES revisions(project_id,id),
    UNIQUE(project_id,id)
);
CREATE TABLE idempotency_results (
    project_id uuid NOT NULL REFERENCES projects,
    actor_id uuid NOT NULL REFERENCES users,
    key text NOT NULL,
    digest text NOT NULL,
    response jsonb NOT NULL,
    status integer NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(project_id,actor_id,key)
);
CREATE FUNCTION reject_immutable_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'immutable record' USING ERRCODE='23514'; END;
$$;
CREATE TRIGGER revisions_immutable BEFORE UPDATE OR DELETE ON revisions
    FOR EACH ROW EXECUTE FUNCTION reject_immutable_change();
CREATE TRIGGER artifacts_immutable BEFORE UPDATE OR DELETE ON artifacts
    FOR EACH ROW EXECUTE FUNCTION reject_immutable_change();
