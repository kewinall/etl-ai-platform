# P4-04e5 dedicated staging verifier

This batch adds a trusted Host callback for one immutable `etl_ai_p4_stage`
attempt. It runs the bound Hop file as `etl_ai_trial_runner`, then starts a
separate read-only `etl_ai_trial_verifier` container. The fixed verifier checks
the one-row synthetic oracle (`001`, exact decimal `10.25`) and emits no secret.
Passwords enter the containers only through stdin; the callback does not own
final-table or ledger publication and has no automatic retry.

`p4_staging_verification.record` now binds the verifier identity and pinned
source digest to the sealed `staging_schema` in both the immutable publication
plan and attempt manifest. A P0 verifier receipt is rejected for a runtime
stage. The Host pre-write gate uses only the dedicated runtime role secrets
when `ETL_AI_P4_RUNTIME_STAGE=enabled`, regardless of the historical connection
activation credential source. The old isolated P0 path remains available when
that flag is absent.

This batch does not enable the live P4 flags or queue. The runtime publication
contract, final writer, independent final verifier, reconciliation and
platform-level P0 T01–T10 revalidation remain subsequent P4 gates. Keep
`vertica-lab` stopped and restore its 8 GiB RAM / 16 GiB swap settings after
each physical test. Existing external attempts must remain `UNKNOWN` until
independent reconciliation; do not replay them.

Verification: `make check`, `make test-p1`, fixed Java source digest and image
compile check. A future physical stage test must use a fresh verified offline
Vertica backup, temporary 6 GiB lab limit, ≥3 GiB host available reserve,
and post-test backup/restore proof before any live switch.
