# P4-04e7 dedicated final writer and independent verifier

The dedicated runtime writer uses `etl_ai_trial_runner` and fixed
`etl_ai_p4_runtime` guard, fence and ledger tables. It reads only the Run's
`etl_ai_p4_stage.stg_<RunUUID>` table and writes exactly one synthetic row to
`etl_ai_p4_synthetic.copied` together with its ledger row in one transaction.
The separate verifier uses `etl_ai_trial_verifier` with read-only JDBC and
checks final row, exact decimal value and ledger equality. Source files and
image digests are pinned. Credentials enter containers through stdin only.

The trusted host callback accepts only the immutable runtime publication
contract, matches the physical stage table to committed PostgreSQL attempts,
checks the complete dedicated-role grant catalog, and never retries. Writer
failure, absent final data or mismatched
verification leaves the external result UNKNOWN for reconciliation. A
successful observation is still recorded as UNKNOWN until an independent
reconciliation and human confirmation produce a terminal task state.

The P0 writer/verifier retain their isolated destination. The runtime final
receipt binds the dedicated verifier program to the runtime target. Live P4
flags and queue stay off. Physical integration, runtime fencer and absent
verifier, platform P0 T01–T10 and safe recovery remain required before P4 exit.
