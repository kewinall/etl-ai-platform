ALTER TABLE source_uploads ADD CONSTRAINT upload_batch_binding
    UNIQUE(project_id,job_id,source_id,business_date,batch_code,id);
CREATE TABLE active_sources (
    id uuid PRIMARY KEY,
    project_id uuid NOT NULL,
    job_id uuid NOT NULL,
    source_id uuid NOT NULL,
    business_date date NOT NULL,
    batch_code text NOT NULL,
    upload_id uuid NOT NULL REFERENCES source_validations(upload_id),
    version integer NOT NULL CHECK(version>0),
    selected_by uuid NOT NULL REFERENCES users,
    selected_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE(project_id,source_id,business_date,batch_code),
    UNIQUE(project_id,id),
    FOREIGN KEY(project_id,job_id,source_id,business_date,batch_code,upload_id)
        REFERENCES source_uploads(project_id,job_id,source_id,business_date,batch_code,id)
);
CREATE TABLE source_selection_history (
    selection_id uuid NOT NULL,
    version integer NOT NULL,
    project_id uuid NOT NULL,
    upload_id uuid NOT NULL REFERENCES source_validations(upload_id),
    selected_by uuid NOT NULL REFERENCES users,
    selected_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY(selection_id,version),
    FOREIGN KEY(project_id,selection_id) REFERENCES active_sources(project_id,id),
    FOREIGN KEY(project_id,upload_id) REFERENCES source_uploads(project_id,id)
);
CREATE TRIGGER source_selection_history_immutable BEFORE UPDATE OR DELETE ON source_selection_history
    FOR EACH ROW EXECUTE FUNCTION reject_immutable_change();
