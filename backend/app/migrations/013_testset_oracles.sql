CREATE TABLE testset_revisions (
    id uuid PRIMARY KEY,
    project_id uuid NOT NULL,
    job_id uuid NOT NULL,
    design_revision_id uuid NOT NULL,
    number integer NOT NULL CHECK(number>0),
    plan jsonb NOT NULL CHECK(jsonb_typeof(plan)='object'),
    digest text NOT NULL CHECK(length(digest)=64),
    created_by uuid NOT NULL REFERENCES users,
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY(project_id,job_id,design_revision_id) REFERENCES design_revisions(project_id,job_id,id),
    UNIQUE(project_id,id), UNIQUE(project_id,job_id,id), UNIQUE(job_id,number)
);
ALTER TABLE jobs ADD COLUMN testset_version integer NOT NULL DEFAULT 0 CHECK(testset_version>=0);
ALTER TABLE jobs ADD COLUMN head_testset_id uuid;
ALTER TABLE jobs ADD CONSTRAINT job_testset_same_project_job
    FOREIGN KEY(project_id,id,head_testset_id) REFERENCES testset_revisions(project_id,job_id,id);
CREATE TABLE oracle_confirmations (
    id uuid PRIMARY KEY,
    project_id uuid NOT NULL,
    job_id uuid NOT NULL,
    testset_revision_id uuid NOT NULL,
    environment_id uuid NOT NULL,
    mode text NOT NULL CHECK(mode IN ('TRIAL','PRODUCTION')),
    fingerprint text NOT NULL CHECK(length(fingerprint)=64),
    snapshot jsonb NOT NULL CHECK(jsonb_typeof(snapshot)='object'),
    confirmed_by uuid NOT NULL REFERENCES users,
    confirmer_person_id uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY(project_id,job_id,testset_revision_id) REFERENCES testset_revisions(project_id,job_id,id),
    FOREIGN KEY(project_id,environment_id) REFERENCES environments(project_id,id),
    UNIQUE(testset_revision_id,environment_id), UNIQUE(project_id,id)
);
CREATE TRIGGER testsets_immutable BEFORE UPDATE OR DELETE ON testset_revisions
    FOR EACH ROW EXECUTE FUNCTION reject_immutable_change();
CREATE TRIGGER oracle_confirmations_immutable BEFORE UPDATE OR DELETE ON oracle_confirmations
    FOR EACH ROW EXECUTE FUNCTION reject_immutable_change();
