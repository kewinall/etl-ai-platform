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

## Verified result

Same-commit GitLab pipelines #192 and #193 passed. The CSV negative Run at
`b548822` and XLSX negative Run at `4dc8e75` each returned
`P4_CUSTOMER_FALSE_ORACLE_REJECTED`, with two altered staging rows, no
staging receipt, no publication attempt, no final receipt, final=0, ledger=0,
cleanup VERIFIED and no automatic replay. Each physical attempt followed a
fresh offline backup and independent no-network boot restore. The final backup
`83a6d18e184a4623a0be8d4c25d427fb` boot-restored the original P0 counts
and empty P4 final/ledger tables. The lab ended stopped at its original 8/16
GiB limits; the live queue stayed paused. Together with P4-04i4d's positive
CSV/XLSX final tests, this closes the bounded P0 T02 oracle for isolated
approved platform Runs. It does not enable live dispatch.
