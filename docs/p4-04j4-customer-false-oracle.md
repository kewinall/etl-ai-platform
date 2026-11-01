# P4-04j4 customer false COUNT_ROWS oracle

This test uses one approved customer-count API Run with the pinned P0 CSV or
XLSX input. After fixed Hop writes two staging rows, an isolated test-only
administrator changes the north count from one to two before the independent
read-only verifier runs. The verifier must refuse the altered values. The
controller must not record a successful staging receipt, reserve publication,
write final rows or write a ledger row. The consumed Run remains unresolved;
the test does not retry it or release a live queue slot.

The test is restricted to a disposable PostgreSQL fixture and a Run-scoped
Vertica staging table. It requires a stopped lab, a fresh offline backup that
has booted successfully in a separate no-network volume, at least 3 GiB host
memory after starting the temporarily 6 GiB lab and 20 GiB free disk. Run
`make test-p4-customer-false-oracle-vertica FORMAT=CSV MANIFEST=/absolute/path/manifest.json`
and repeat with a separate fresh backup for `FORMAT=XLSX`. The expected
result is `P4_CUSTOMER_FALSE_ORACLE_REJECTED` with final=0, ledger=0,
publication attempts=0, final receipts=0 and cleanup VERIFIED. The lab must
finish stopped at its original 8/16 GiB limits. Unexpected failures retain
their physical scene; no automatic replay is allowed.

The first XLSX attempt at commit `b548822` stopped before the lab started:
the disposable PostgreSQL fixture temporarily reduced host available memory
below the earlier 6.5 GiB startup gate. It did not execute Hop or write
Vertica, so it is not an acceptance result. The isolated test harness now
requires 6 GiB before start, at least 3.5 GiB during startup, and enforces a
3 GiB live floor throughout. This changes only the test's admission threshold;
the fixed 6 GiB lab cap, 20 GiB disk floor and fail-stop watcher remain.
