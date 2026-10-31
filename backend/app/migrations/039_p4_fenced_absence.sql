-- Only a durable external Run fence permits a trusted absence observation.
ALTER TABLE execution_reconciliation_observations
    DROP CONSTRAINT execution_reconciliation_observations_verdict_check;
ALTER TABLE execution_reconciliation_observations
    ADD CONSTRAINT execution_reconciliation_observations_verdict_check
    CHECK (verdict IN ('VERIFIED_COMMITTED','VERIFIED_ABSENT'));
