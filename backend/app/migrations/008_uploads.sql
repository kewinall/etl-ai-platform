CREATE TABLE source_uploads (
    id uuid PRIMARY KEY,
    project_id uuid NOT NULL,
    job_id uuid NOT NULL,
    source_id uuid NOT NULL,
    contract_revision_id uuid NOT NULL,
    business_date date NOT NULL,
    batch_code text NOT NULL CHECK(batch_code ~ '^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$'),
    filename text NOT NULL,
    filename_confirmed boolean NOT NULL,
    expected_bytes bigint NOT NULL CHECK(expected_bytes BETWEEN 1 AND 500000000),
    expected_digest text NOT NULL CHECK(expected_digest ~ '^[0-9a-f]{64}$'),
    received_bytes bigint NOT NULL DEFAULT 0 CHECK(received_bytes>=0 AND received_bytes<=expected_bytes),
    status text NOT NULL DEFAULT 'UPLOADING' CHECK(status IN ('UPLOADING','QUEUED','PARSING','VALID','INVALID','EXPIRED','CANCELLED')),
    original_id uuid,
    created_by uuid NOT NULL REFERENCES users,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    last_activity_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    FOREIGN KEY(project_id,job_id,source_id) REFERENCES sources(project_id,job_id,id),
    FOREIGN KEY(project_id,source_id,contract_revision_id) REFERENCES source_revisions(project_id,source_id,id),
    UNIQUE(project_id,id),
    CHECK((status IN ('UPLOADING','EXPIRED','CANCELLED') AND original_id IS NULL) OR
          (status IN ('QUEUED','PARSING','VALID','INVALID') AND original_id IS NOT NULL))
);
CREATE UNIQUE INDEX one_global_upload ON source_uploads((true)) WHERE status='UPLOADING';
CREATE TABLE source_chunks (
    id uuid PRIMARY KEY,
    project_id uuid NOT NULL,
    upload_id uuid NOT NULL,
    byte_offset bigint NOT NULL CHECK(byte_offset>=0),
    size_bytes integer NOT NULL CHECK(size_bytes BETWEEN 1 AND 524288),
    digest text NOT NULL CHECK(digest ~ '^[0-9a-f]{64}$'),
    FOREIGN KEY(project_id,upload_id) REFERENCES source_uploads(project_id,id),
    UNIQUE(upload_id,byte_offset)
);
CREATE TRIGGER source_chunks_immutable BEFORE UPDATE OR DELETE ON source_chunks
    FOR EACH ROW EXECUTE FUNCTION reject_immutable_change();
CREATE FUNCTION protect_upload_identity() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF (to_jsonb(NEW)-ARRAY['status','received_bytes','last_activity_at','original_id']) IS DISTINCT FROM
       (to_jsonb(OLD)-ARRAY['status','received_bytes','last_activity_at','original_id']) OR
       (OLD.original_id IS NOT NULL AND (NEW.original_id IS DISTINCT FROM OLD.original_id OR NEW.received_bytes<>OLD.received_bytes)) THEN
        RAISE EXCEPTION 'immutable upload identity' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER source_upload_identity BEFORE UPDATE ON source_uploads
    FOR EACH ROW EXECUTE FUNCTION protect_upload_identity();
