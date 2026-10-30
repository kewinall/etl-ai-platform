ALTER TABLE environment_connections
    ADD COLUMN credential_source text NOT NULL DEFAULT 'STAGED_HOST'
        CHECK (credential_source IN ('STAGED_HOST','P0_LAB'));

CREATE TABLE connection_proofs (
    id uuid PRIMARY KEY,
    project_id uuid NOT NULL,
    environment_id uuid NOT NULL,
    connection_id uuid NOT NULL,
    connection_version integer NOT NULL CHECK (connection_version > 0),
    secret_id uuid NOT NULL,
    endpoint_host text NOT NULL CHECK (endpoint_host = 'vertica-lab'),
    endpoint_port integer NOT NULL CHECK (endpoint_port = 5433),
    database_name text NOT NULL CHECK (database_name = 'AIServer'),
    credential_source text NOT NULL CHECK (credential_source = 'P0_LAB'),
    runner_verified boolean NOT NULL,
    verifier_verified boolean NOT NULL,
    probe_image_digest text NOT NULL CHECK (probe_image_digest ~ '^sha256:[0-9a-f]{64}$'),
    verified_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL,
    consumed_at timestamptz,
    CHECK (expires_at > verified_at AND expires_at <= verified_at + interval '15 minutes'),
    FOREIGN KEY (project_id,environment_id,connection_id)
        REFERENCES environment_connections(project_id,environment_id,id)
);
CREATE INDEX connection_proofs_available
    ON connection_proofs(project_id,environment_id,connection_id,verified_at DESC)
    WHERE consumed_at IS NULL;

CREATE FUNCTION protect_connection_proof() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'connection proof is immutable';
    END IF;
    IF OLD.consumed_at IS NOT NULL OR NEW.consumed_at IS NULL OR
       (to_jsonb(NEW) - 'consumed_at') <> (to_jsonb(OLD) - 'consumed_at') THEN
        RAISE EXCEPTION 'connection proof is immutable except consumption';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER connection_proofs_protect BEFORE UPDATE OR DELETE ON connection_proofs
    FOR EACH ROW EXECUTE FUNCTION protect_connection_proof();
