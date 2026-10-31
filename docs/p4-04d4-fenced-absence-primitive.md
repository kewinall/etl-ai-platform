# P4-04d4 — isolated fenced-absence primitive

This batch establishes the physical prerequisite for a safe `VERIFIED_ABSENT` decision. It does **not** enable live P4 dispatch, convert an `UNKNOWN` attempt to failed, release its queue slot, or authorize a replay. The platform observer and human confirmation still accept only `VERIFIED_COMMITTED`.

## Boundary

The fixed `P4FinalWriter.java` takes the existing `synthetic.copied` write-guard row lock, then checks `etl_ai_p4_trial.fenced_runs` for its canonical Run ID before reading staging or inserting final/ledger rows. The fixed `P4RunFence.java` updates that same guard row before inserting an immutable Run fence. Thus the fence waits for any earlier writer transaction; any later writer sees the fence while it holds the guard and exits with `FENCED`. A read-only `P4AbsentVerifier.java` accepts absence only when the exact Run ID, scope digest and task ID match one committed fence and both final and ledger contain zero relevant rows. A zero-row read without a fence is rejected.

The isolated test creates and removes `fenced_runs` in the P4 trial schema. It uses the authorized P0 runner and verifier test credentials only inside the isolated test; no new live credential or privilege is provisioned. The fence role in this batch is a test capability, not a production permission design. Fixed Java source digests are checked before execution. Credential values pass through stdin and are not printed or stored in Git, API, PostgreSQL or logs.

## Verification

Run `make check` and `make test-p4-api-run-vertica` after confirming the lab is stopped with its original 8 GiB/16 GiB limits and host resource floors. The physical test starts an old writer, waits until its final insert is uncommitted, starts a competing fence, proves the fence cannot commit while the old transaction holds the guard, stops the old writer, then confirms the fence commits. It rejects an unfenced zero-row result, accepts an exact fenced zero-row proof, rejects a mismatched fence, makes same-key fencing idempotent, and confirms a later attempt from the old Run returns `FENCED`. It also reruns the earlier rollback, duplicate, concurrent scope, lost-ACK and stale transaction checks, and verifies P0 final/ledger counts are unchanged.

The lab must be stopped and restored to original limits after the test. The next batch must bind fencing to a particular persisted `UNKNOWN` attempt, add an append-only PostgreSQL absence proof and a human decision, and verify no stale controller can launch a writer across this boundary before any slot is released. Until then, absence remains `UNKNOWN` in the platform.
