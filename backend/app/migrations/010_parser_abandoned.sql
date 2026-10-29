ALTER TABLE source_uploads DROP CONSTRAINT source_uploads_status_check;
ALTER TABLE source_uploads ADD CONSTRAINT source_uploads_status_check
    CHECK(status IN ('UPLOADING','QUEUED','PARSING','VALID','INVALID','EXPIRED','CANCELLED','ABANDONED'));
ALTER TABLE source_uploads DROP CONSTRAINT source_uploads_check1;
ALTER TABLE source_uploads ADD CONSTRAINT source_uploads_original_state_check
    CHECK((status IN ('UPLOADING','EXPIRED','CANCELLED') AND original_id IS NULL) OR
          (status IN ('QUEUED','PARSING','VALID','INVALID','ABANDONED') AND original_id IS NOT NULL));
