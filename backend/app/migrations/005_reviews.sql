CREATE TABLE review_items (
    id uuid PRIMARY KEY,
    project_id uuid NOT NULL,
    job_id uuid NOT NULL,
    revision_id uuid NOT NULL,
    environment_id uuid NOT NULL,
    mode text NOT NULL CHECK(mode IN ('TRIAL','PRODUCTION')),
    stage integer NOT NULL CHECK(stage BETWEEN 2 AND 7),
    snapshot jsonb NOT NULL,
    fingerprint text NOT NULL CHECK(length(fingerprint)=64),
    submitted_by uuid NOT NULL REFERENCES users,
    assigned_to uuid NOT NULL REFERENCES users,
    status text NOT NULL DEFAULT 'PENDING' CHECK(status IN ('PENDING','APPROVED','RETURNED','SUPERSEDED')),
    version integer NOT NULL DEFAULT 1,
    due_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY(project_id,job_id,revision_id) REFERENCES revisions(project_id,job_id,id),
    FOREIGN KEY(project_id,environment_id) REFERENCES environments(project_id,id),
    UNIQUE(project_id,id)
);
CREATE UNIQUE INDEX one_pending_review ON review_items(job_id,environment_id,stage) WHERE status='PENDING';
CREATE TABLE approvals (
    id uuid PRIMARY KEY,
    project_id uuid NOT NULL,
    review_id uuid NOT NULL UNIQUE,
    reviewer_id uuid NOT NULL REFERENCES users,
    reviewer_person_id uuid NOT NULL,
    fingerprint text NOT NULL,
    mode text NOT NULL CHECK(mode IN ('TRIAL','PRODUCTION')),
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY(project_id,review_id) REFERENCES review_items(project_id,id),
    UNIQUE(project_id,id)
);
CREATE TABLE approval_invalidations (
    approval_id uuid PRIMARY KEY REFERENCES approvals,
    project_id uuid NOT NULL,
    new_revision_id uuid NOT NULL,
    reason text NOT NULL,
    semantic_restart_stage integer NOT NULL CHECK(semantic_restart_stage BETWEEN 2 AND 4),
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY(project_id,approval_id) REFERENCES approvals(project_id,id),
    FOREIGN KEY(project_id,new_revision_id) REFERENCES revisions(project_id,id)
);
CREATE TABLE review_returns (
    review_id uuid PRIMARY KEY REFERENCES review_items,
    returned_by uuid NOT NULL REFERENCES users,
    reason text NOT NULL,
    items text[] NOT NULL CHECK(cardinality(items)>0),
    assignee_id uuid NOT NULL REFERENCES users,
    due_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER approvals_immutable BEFORE UPDATE OR DELETE ON approvals
    FOR EACH ROW EXECUTE FUNCTION reject_immutable_change();
CREATE TRIGGER approval_invalidations_immutable BEFORE UPDATE OR DELETE ON approval_invalidations
    FOR EACH ROW EXECUTE FUNCTION reject_immutable_change();
CREATE TRIGGER review_returns_immutable BEFORE UPDATE OR DELETE ON review_returns
    FOR EACH ROW EXECUTE FUNCTION reject_immutable_change();
