CREATE TABLE work_items (
    id uuid PRIMARY KEY,
    project_id uuid NOT NULL,
    review_id uuid NOT NULL UNIQUE,
    assigned_to uuid NOT NULL REFERENCES users,
    created_by uuid NOT NULL REFERENCES users,
    returned_by uuid REFERENCES users,
    due_at timestamptz,
    reminded_at timestamptz,
    closed_at timestamptz,
    version integer NOT NULL DEFAULT 1,
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY(project_id,review_id) REFERENCES review_items(project_id,id)
);
INSERT INTO work_items(id,project_id,review_id,assigned_to,created_by,returned_by,due_at,closed_at)
SELECT r.id,r.project_id,r.id,coalesce(t.assignee_id,r.assigned_to),r.submitted_by,t.returned_by,
       CASE WHEN t.review_id IS NULL THEN r.due_at ELSE t.due_at END,
       CASE WHEN r.status IN ('APPROVED','SUPERSEDED') THEN now() ELSE NULL END
FROM review_items r LEFT JOIN review_returns t ON t.review_id=r.id;
CREATE INDEX work_items_due ON work_items(due_at) WHERE closed_at IS NULL AND reminded_at IS NULL;
