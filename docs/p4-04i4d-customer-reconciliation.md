# P4-04i4d customer duplicate and UNKNOWN reconciliation gate

The approved customer CSV/XLSX physical test now exercises the fixed customer
writer a second time before cleanup. The second attempt must return
`ALREADY_PUBLISHED` while final rows stay at two and ledger rows stay at one.

The isolated PostgreSQL fixture then expires the original worker heartbeat and
proves that the task becomes `UNKNOWN`, another HOP task stays queued, and stale
heartbeat/final-receipt calls are fenced. A project operator requests
reconciliation. The trusted host checks that the old writer is absent and runs
the fixed customer read-only verifier with the dedicated runtime identity.
The fixture checks the append-only proof and requires human confirmation before
the original task becomes `SUCCEEDED` and the next HOP slot can be claimed.
The physical writer is never replayed during reconciliation.

The first CSV physical run at commit `04b3ec6` wrote the exact two final rows
and one ledger row, but the reconciliation gate queried the live platform's
stage catalog instead of the isolated fixture's catalog. It correctly refused
to confirm and retained `UNKNOWN`. A failure-scene backup was independently
booted and its exact stage/final/ledger/guard values matched the source. Only
that Run's rows, stage table, and guard generation were then cleaned; all target
counts and the dedicated grant matrix returned to baseline. The test harness
now carries the isolated stage catalog through trusted reconciliation. The
failed run is not credited as an acceptance pass.

This remains an isolated acceptance gate. Live trial dispatch stays paused.
Run the same-commit GitLab CI before deploying the fixed image. For each CSV
and XLSX attempt, obtain a fresh Vertica backup, independently boot-restore it,
run `make test-p4-customer-final-vertica FORMAT=CSV|XLSX MANIFEST=...`, and
independently boot-restore a final backup. On failure retain the physical scene
for manual investigation; do not automatically rerun the writer.
