ALTER TABLE testset_revisions ADD COLUMN change_reason text;
ALTER TABLE testset_revisions ADD CONSTRAINT testset_change_reason_length
    CHECK(change_reason IS NULL OR (length(btrim(change_reason)) BETWEEN 1 AND 1000));
