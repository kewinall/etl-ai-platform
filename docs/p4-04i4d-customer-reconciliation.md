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

This remains an isolated acceptance gate. Live trial dispatch stays paused.
Run the same-commit GitLab CI before deploying the fixed image. For each CSV
and XLSX attempt, obtain a fresh Vertica backup, independently boot-restore it,
run `make test-p4-customer-final-vertica FORMAT=CSV|XLSX MANIFEST=...`, and
independently boot-restore a final backup. On failure retain the physical scene
for manual investigation; do not automatically rerun the writer.
