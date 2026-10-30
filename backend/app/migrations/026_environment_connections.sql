CREATE TABLE environment_connections (
    id uuid PRIMARY KEY,
    project_id uuid NOT NULL,
    environment_id uuid NOT NULL,
    connection_ref text NOT NULL CHECK (connection_ref ~ '^[A-Za-z][A-Za-z0-9_-]{0,63}$'),
    engine text NOT NULL CHECK (engine = 'VERTICA'),
    endpoint_host text NOT NULL CHECK (endpoint_host = 'vertica-lab'),
    endpoint_port integer NOT NULL CHECK (endpoint_port = 5433),
    database_name text NOT NULL CHECK (database_name ~ '^[A-Za-z_][A-Za-z0-9_]{0,127}$'),
    secret_id uuid NOT NULL UNIQUE,
    credential_state text NOT NULL DEFAULT 'UNPROVISIONED'
        CHECK (credential_state IN ('UNPROVISIONED','ACTIVE','REVOKED')),
    verified_at timestamptz,
    version integer NOT NULL DEFAULT 1 CHECK (version > 0),
    created_by uuid NOT NULL REFERENCES users,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (project_id,environment_id) REFERENCES environments(project_id,id),
    UNIQUE (project_id,environment_id,connection_ref),
    UNIQUE (project_id,environment_id,id)
);
CREATE INDEX environment_connections_project_environment
    ON environment_connections(project_id,environment_id);
