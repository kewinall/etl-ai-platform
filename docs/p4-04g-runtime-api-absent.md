# P4-04g integrated runtime absent Run

This isolated test uses an approved API Run, the activated `aiserver_trial`
connection, dedicated runtime roles and a disposable PostgreSQL database.
The trusted controller consumes the grant, executes Hop staging and reserves
one immutable publication attempt. A fixed test writer writes inside an open
transaction and is stopped before commit. The test verifies zero final and
ledger rows, then expires the old lease to UNKNOWN and proves another HOP
task stays blocked.

The trusted host applies the permanent Vertica fence with the dedicated
fencer, obtains a fresh read-only zero-row proof with the dedicated verifier,
and records it through the API bridge. Human API confirmation closes the Run
as FAILED and releases the queue slot only after that proof. A stale writer
retry must return FENCED. Test rows and the fence are removed only after all
assertions pass. On failure, the physical scene remains for reconciliation.

Run from the canonical deployment checkout with live P4 dispatch disabled:

1. Confirm the queue is paused and `vertica-lab` is stopped at 8 GiB memory
   and 16 GiB memory plus swap.
2. Run `make backup-p4-vertica`, then
   `make restore-check-p4-vertica MANIFEST=/absolute/path/manifest.json`.
3. Run `make test-p4-runtime-api-absent-vertica MANIFEST=/absolute/path/manifest.json`.
4. On success, repeat the offline Vertica backup and isolated restore check.
   Verify the queue is still paused, the lab is stopped at 8/16 GiB, and the
   host retained at least 3 GiB available memory throughout.

This proves the integrated absent and human FAILED path. P0 T01–T10 platform
revalidation and remaining recovery/resource gates are separate P4 exit work.
