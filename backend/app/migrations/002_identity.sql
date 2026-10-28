ALTER TABLE users ADD COLUMN eligible_roles text[] NOT NULL DEFAULT ARRAY['viewer'];
CREATE TABLE sessions (
    token_digest text PRIMARY KEY,
    user_id uuid NOT NULL REFERENCES users,
    auth_version integer NOT NULL,
    csrf_digest text NOT NULL,
    mode text NOT NULL CHECK(mode IN ('trial_http','production')),
    created_at timestamptz NOT NULL DEFAULT now(),
    last_seen_at timestamptz NOT NULL DEFAULT now(),
    revoked_at timestamptz
);
CREATE INDEX sessions_user ON sessions(user_id);
CREATE TABLE identity_tokens (
    digest text PRIMARY KEY,
    user_id uuid REFERENCES users,
    kind text NOT NULL CHECK(kind IN ('bootstrap','activation','reset')),
    expires_at timestamptz NOT NULL DEFAULT now() + interval '24 hours',
    consumed_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE login_limits (
    username text PRIMARY KEY,
    failures integer NOT NULL DEFAULT 0,
    window_start timestamptz NOT NULL DEFAULT now(),
    locked_until timestamptz
);
CREATE TABLE environment_grants (
    project_id uuid NOT NULL,
    environment_id uuid NOT NULL,
    user_id uuid NOT NULL,
    actions text[] NOT NULL,
    PRIMARY KEY(project_id,environment_id,user_id),
    FOREIGN KEY(project_id,environment_id) REFERENCES environments(project_id,id),
    FOREIGN KEY(project_id,user_id) REFERENCES memberships(project_id,user_id) ON DELETE CASCADE
);
CREATE TABLE identity_audit (
    id uuid PRIMARY KEY,
    actor_id uuid REFERENCES users,
    subject_id uuid REFERENCES users,
    action text NOT NULL,
    detail jsonb NOT NULL DEFAULT '{}',
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER identity_audit_immutable BEFORE UPDATE OR DELETE ON identity_audit
    FOR EACH ROW EXECUTE FUNCTION reject_immutable_change();
CREATE TABLE control_commands (
    actor_id uuid NOT NULL REFERENCES users,
    key text NOT NULL,
    digest text NOT NULL,
    response jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(actor_id,key)
);
