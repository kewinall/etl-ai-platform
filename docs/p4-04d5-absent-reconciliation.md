# P4-04d5 — fenced absence observation and human failure closure

This batch connects the isolated physical fence from P4-04d4 to the trusted host observation, PostgreSQL proof and human decision path. It does not enable live P4 dispatch or automatic replay. The queue remains paused and the live observer flag remains off.

## Decision boundary

For an exact persisted `UNKNOWN` P4 task, the host bridge reads its immutable publication attempt scope. The host refuses to proceed while the original fixed writer container exists. It then runs the fixed Vertica fence, which serializes with the writer's global guard row, checks again for the old writer, and runs a separate read-only verifier. Only a committed exact Run/task/scope fence plus zero final and ledger rows produces `VERIFIED_ABSENT`. The bridge persists an append-only evidence digest bound to project, Run, task, epoch, worker, request, intent, publication contract and optional original final receipt. A mismatch, missing fence, live old writer, nonzero rows or changed scope leaves the task `UNKNOWN` and retains its HOP slot.

Migration 039 permits `VERIFIED_ABSENT` beside `VERIFIED_COMMITTED` in the immutable observation table. The same role-checked, idempotent human API now closes a fresh exact committed proof as `SUCCEEDED` or a fresh exact fenced absence proof as `FAILED`. It fences the old queue worker by increasing the epoch and clears the lease under the queue lock. The audit event and outbox are in the same PostgreSQL transaction. Neither outcome automatically replays the ETL. The UI shows a distinct failure confirmation and keeps the proof digest visible.

## Verification and limits

`make check`, `make test-p1`, the isolated `make test-p4-api-run-vertica` and both browser verdict scenarios must pass. PostgreSQL tests check missing/tampered fence evidence, stale or wrong proof digest, idempotent observation, human `FAILED` closure and stale worker rejection. The physical Vertica test proves the fence waits for an old uncommitted writer, blocks its later retry, and allows the trusted host to reobserve exact fenced absence. The browser tests exercise committed and absent confirmation at 1280/390 pixels with keyboard operation and no JavaScript errors.

The physical host test uses a simulated bridge receipt for its separate PostgreSQL observation; the PostgreSQL suite verifies the real persisted bridge contract. A full single-run absent case through the complete platform with dedicated runtime credentials is still required before P4 exit. The test-only P0 runner/verifier credentials cannot be used for live runtime. The Vertica trial schema fence table and dedicated runtime roles must be provisioned, and controlled host operations must be deployed, before enabling the live observer or dispatch. P0 T01–T10 must then be rerun on the integrated platform. Until those gates pass, `vertica-lab` stays stopped at its original limits, P4 flags stay off, and the trial queue remains paused.
