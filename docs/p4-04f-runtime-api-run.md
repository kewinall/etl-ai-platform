# P4-04f integrated runtime API Run

The isolated test creates a real approved S1–S4 synthetic Run through the
application API, with an activated `aiserver_trial` connection and target
`etl_ai_p4_synthetic.copied`. The application runs against a disposable
PostgreSQL database. The test uses the actual stopped Vertica lab and the
dedicated runtime runner, verifier and fencer secrets; it never reads P0
secrets or enables dispatch in the deployed trial platform.

The trusted host controller claims one HOP task, checks its lease and current
authorization, consumes one grant, seals the Run-specific stage bundle,
provisions the physical table, executes fixed Hop staging, checks the row with
the separate verifier, reserves a publication attempt, and writes final data
and the ledger once. The external result remains UNKNOWN. The fixture then
marks the worker stale, proves new HOP work is blocked and the old worker is
fenced, asks for reconciliation, obtains a fresh dedicated read-only proof,
and requires a human API confirmation before releasing the slot. Physical
rows and grants are checked and test data is removed only after success.

Run only from the canonical deployment checkout:

1. Confirm queue paused, P4 live flags off, and `vertica-lab` stopped at its
   original 8/16 GiB limits.
2. Run `make backup-p4-vertica`, then
   `make restore-check-p4-vertica MANIFEST=/absolute/path/manifest.json`.
3. Run `make test-p4-runtime-api-run-vertica MANIFEST=...` using that fresh
   manifest. A failure retains the Vertica scene for manual reconciliation.
4. On success, repeat the offline backup and isolated restore check, verify
   the platform queue remains paused and the lab is stopped at 8/16 GiB.

The test uses the production validation logic for committed PostgreSQL stage
catalog rows, pointed at the isolated database. It proves an integrated
positive Run. An integrated absent Run, P0 T01–T10 platform revalidation,
recovery and resource gates remain before P4 exit or live dispatch.
