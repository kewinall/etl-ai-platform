-- Admit the pinned five-row P0 decimal oracle. Historical receipts remain intact.
ALTER TABLE execution_final_verifications
    DROP CONSTRAINT execution_final_verifications_profile_rows_check;

ALTER TABLE execution_final_verifications
    ADD CONSTRAINT execution_final_verifications_profile_rows_check
    CHECK (
        (verifier_profile = 'P4_RUN_SYNTHETIC_V1' AND final_rows = 1)
        OR (verifier_profile = 'P4_RUN_CUSTOMER_COUNT_V1' AND final_rows = 2)
        OR (verifier_profile = 'P4_RUN_P0_DECIMAL_V1' AND final_rows = 5)
    );
