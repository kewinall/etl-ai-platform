-- Admit only the pinned customer two-row final oracle alongside the original
-- one-row synthetic oracle. Existing immutable receipts retain their meaning.
ALTER TABLE execution_final_verifications
    DROP CONSTRAINT execution_final_verifications_verifier_profile_check,
    DROP CONSTRAINT execution_final_verifications_final_rows_check;

ALTER TABLE execution_final_verifications
    ADD CONSTRAINT execution_final_verifications_profile_rows_check
    CHECK (
        (verifier_profile = 'P4_RUN_SYNTHETIC_V1' AND final_rows = 1)
        OR
        (verifier_profile = 'P4_RUN_CUSTOMER_COUNT_V1' AND final_rows = 2)
    );
