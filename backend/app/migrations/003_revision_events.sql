CREATE TABLE drafts (
    id uuid PRIMARY KEY,
    project_id uuid NOT NULL,
    job_id uuid NOT NULL,
    user_id uuid NOT NULL REFERENCES users,
    base_version text NOT NULL,
    spec jsonb NOT NULL,
    reason text NOT NULL CHECK(reason IN ('manual','conflict')),
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY(project_id,job_id) REFERENCES jobs(project_id,id),
    UNIQUE(project_id,id)
);
CREATE TABLE audit_events (
    id uuid PRIMARY KEY,
    project_id uuid NOT NULL REFERENCES projects,
    actor_id uuid NOT NULL REFERENCES users,
    kind text NOT NULL,
    subject_id uuid NOT NULL,
    payload jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(project_id,id)
);
CREATE TRIGGER audit_events_immutable BEFORE UPDATE OR DELETE ON audit_events
    FOR EACH ROW EXECUTE FUNCTION reject_immutable_change();
CREATE TABLE outbox (
    event_id uuid PRIMARY KEY,
    project_id uuid NOT NULL,
    recipient_ids uuid[] NOT NULL,
    status text NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','delivered')),
    attempts integer NOT NULL DEFAULT 0,
    available_at timestamptz NOT NULL DEFAULT now(),
    last_error text,
    delivered_at timestamptz,
    FOREIGN KEY(project_id,event_id) REFERENCES audit_events(project_id,id)
);
CREATE TABLE notifications (
    id uuid PRIMARY KEY,
    project_id uuid NOT NULL,
    event_id uuid NOT NULL,
    recipient_id uuid NOT NULL REFERENCES users,
    kind text NOT NULL,
    payload jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY(project_id,event_id) REFERENCES audit_events(project_id,id),
    UNIQUE(event_id,recipient_id,kind)
);
CREATE TRIGGER notifications_immutable BEFORE UPDATE OR DELETE ON notifications
    FOR EACH ROW EXECUTE FUNCTION reject_immutable_change();
CREATE TABLE notification_reads (
    notification_id uuid PRIMARY KEY REFERENCES notifications,
    user_id uuid NOT NULL REFERENCES users,
    read_at timestamptz NOT NULL DEFAULT now()
);
