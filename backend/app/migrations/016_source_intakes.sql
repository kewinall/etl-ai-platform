CREATE TABLE source_intakes (
    id uuid PRIMARY KEY,
    project_id uuid NOT NULL,
    job_id uuid NOT NULL,
    filename text NOT NULL,
    format text NOT NULL CHECK(format IN ('CSV','XLSX')),
    sheet_name text,
    header_row integer NOT NULL DEFAULT 1 CHECK(header_row BETWEEN 1 AND 1048576),
    expected_bytes bigint NOT NULL CHECK(expected_bytes BETWEEN 1 AND 500000000),
    expected_digest text NOT NULL CHECK(expected_digest ~ '^[0-9a-f]{64}$'),
    received_bytes bigint NOT NULL DEFAULT 0 CHECK(received_bytes>=0 AND received_bytes<=expected_bytes),
    status text NOT NULL DEFAULT 'UPLOADING' CHECK(status IN
        ('UPLOADING','QUEUED','PARSING','VALID','INVALID','EXPIRED','CANCELLED','ABANDONED')),
    original_id uuid,
    created_by uuid NOT NULL REFERENCES users,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    last_activity_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    FOREIGN KEY(project_id,job_id) REFERENCES jobs(project_id,id),
    UNIQUE(project_id,id),
    CHECK((status IN ('UPLOADING','EXPIRED','CANCELLED') AND original_id IS NULL) OR
          (status IN ('QUEUED','PARSING','VALID','INVALID','ABANDONED') AND original_id IS NOT NULL))
);
CREATE UNIQUE INDEX one_global_intake_upload ON source_intakes((true)) WHERE status='UPLOADING';
CREATE TABLE intake_chunks (
    id uuid PRIMARY KEY,
    project_id uuid NOT NULL,
    intake_id uuid NOT NULL,
    byte_offset bigint NOT NULL CHECK(byte_offset>=0),
    size_bytes integer NOT NULL CHECK(size_bytes BETWEEN 1 AND 524288),
    digest text NOT NULL CHECK(digest ~ '^[0-9a-f]{64}$'),
    FOREIGN KEY(project_id,intake_id) REFERENCES source_intakes(project_id,id),
    UNIQUE(intake_id,byte_offset)
);
CREATE TRIGGER intake_chunks_immutable BEFORE UPDATE OR DELETE ON intake_chunks
    FOR EACH ROW EXECUTE FUNCTION reject_immutable_change();
CREATE FUNCTION protect_intake_identity() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF (to_jsonb(NEW)-ARRAY['status','received_bytes','last_activity_at','original_id']) IS DISTINCT FROM
       (to_jsonb(OLD)-ARRAY['status','received_bytes','last_activity_at','original_id']) OR
       (OLD.original_id IS NOT NULL AND (NEW.original_id IS DISTINCT FROM OLD.original_id OR NEW.received_bytes<>OLD.received_bytes)) THEN
        RAISE EXCEPTION 'immutable intake identity' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER source_intake_identity BEFORE UPDATE ON source_intakes
    FOR EACH ROW EXECUTE FUNCTION protect_intake_identity();
CREATE INDEX source_intakes_job ON source_intakes(project_id,job_id,created_at);
