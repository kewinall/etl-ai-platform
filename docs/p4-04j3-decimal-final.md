# P4-04j3 P0 decimal final／ledger gate

The only admitted input is the approved P0 five-row CSV or XLSX source already
bound to one Run. Its final table is `etl_ai_p4_decimal.raw_rows` with `row_id`,
nullable `group_id`, nullable `amount NUMERIC(18,2)`, `quantity INT` and three
platform batch columns. The fixed writer checks all five staging values before
one transaction inserts five final rows and one ledger row. The independent
verifier reads exact final values, NULLs, decimal scale, row sequence and ledger.
One Run reserves one publication attempt; the same batch/scope cannot publish
again. An ambiguous result remains UNKNOWN until the old writer is absent,
a fresh independent proof is recorded and a human confirms it.

The isolated physical gate runs only from the canonical deployment checkout
after same-commit GitLab CI, fixed-image deployment, runtime schema provisioning
and a fresh offline Vertica backup that has booted in an isolated restore volume.
Run `make test-p4-decimal-final-vertica FORMAT=CSV MANIFEST=/absolute/path/manifest.json`
and repeat with `FORMAT=XLSX` using a separate fresh verified backup. The test
temporarily caps the stopped lab at 6 GiB, preserves at least 3 GiB host memory
and 20 GiB disk, and restores its original stopped 8/16 GiB limits. A failed
test retains the physical scene for manual reconciliation without replay.

The test must prove final=5, ledger=1, exact read-only destination values,
duplicate writer `ALREADY_PUBLISHED`, stale worker rejection, fresh committed
proof, human confirmation and cleanup to zero. The P0 T03 oracle still has
additional empty/escape/Unicode and order cases after this bounded gate.
