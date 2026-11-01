# P4-04h P0 T01–T10 平台重驗對照

Source of truth: WS-0059 P0 runtime report at commit
`1e5cbcbf39c9af18b38072b7df2d23f9ec4adeb2`. The P0 results establish
the required oracle; they are not credited as new-platform results. A passing
P3 Hop component probe is also insufficient to claim a full API Run.

| Case | P0 oracle | Current new-platform evidence | Remaining platform gate |
|---|---|---|---|
| T01 | Versions and no collisions; runner/verifier least privilege and 42501 denials | P4-04d6 dedicated role isolation; P4-04e runtime schema/grants; P4-04f/g use dedicated roles | Repeat explicit forbidden DDL/DML/read matrix against dedicated runtime roles and preserve version/name inventory |
| T02 | CSV/XLSX 1 north, 2 south; reject false COUNT_ROWS answer | P4-04i1 fixed Hop H2 staging probe; P4-04i2 approved API Run to isolated PostgreSQL staging bundle; P4-04i3 fixed physical staging profile and read-only verifier, pending direct Vertica run | Feed both formats through approved API Runs and physical staging verifier, then guarded final and independent destination verifier; reject false oracle |
| T03 | Exact decimal/NULL/empty/escape/Unicode readback and codepoint order | P3 typed source/cast/sort probes; P4-04f/g only fixed one-row decimal Run | Extend approved runtime profile and independent target oracle for full five-row cases |
| T04 | Zero rows, all-NULL group, wrong final type rejected with no final/ledger | P3 negative source probes; P4 fixed one-row Run | Full API Run negative cases, including no final/ledger and nonzero Hop exit |
| T05 | Rollback between final and ledger leaves both zero | P4-04c5 test using P0 test role; P4-04g interrupted runtime writer proves uncommitted rollback | Dedicated runtime rollback-before-ledger fault in integrated API Run or fixed physical contract |
| T06 | Same batch/revision/job alias never duplicates; PK and scope UNIQUE 23505 | P4-04e9 dedicated runtime duplicate returns ALREADY_PUBLISHED; P4-04f/g immutable contract | Cross-revision/job alias mapping and actual unique-constraint rejects on new platform |
| T07 | Two JDBC writers contend for guard; one final/ledger | P4-04c5 P0-role physical race; P4-04e9 dedicated fencer waits old writer | Dedicated runtime writer/ writer race with API-bound scope |
| T08 | COMMIT ACK lost after commit; UNKNOWN, independent committed proof, zero replay | P4-04c7 P0-role API Run; P4-04h adds dedicated runtime API Run case | Run the P4-04h physical test and verify exact receipt/proxy/row counts |
| T09 | Stale transaction blocks successor; stop old writer, uncommitted rows vanish | P4-04g dedicated runtime API Run UNKNOWN/absent, stale worker fenced and HOP blocked | Dedicated writer/ writer guard race plus session clearance on new platform |
| T10 | Lab and legacy state restored, no unrelated service change | P4-04f/g pre/post backups, independent restores, original lab 8/16 stopped | Final P4 inventory against preflight, image/port/name/volume and protected source hashes |

The current runtime publisher remains limited to `P4_RUN_SYNTHETIC_V1` and
`etl_ai_p4_synthetic.copied`. P4-04i3 adds a bounded customer staging profile,
selected from the sealed target and P0 source digest, with an independent
two-row read-only oracle. Its `c0002 NUMERIC(18,2)` physical staging column
holds the bounded 1/2 counts losslessly; it does not establish general INT64
support. No customer final writer or ledger path exists yet. T02–T04 cannot be
claimed by relabeling the one-row Run or by passing a staging-only probe. Keep
live dispatch off
until every row above has direct platform evidence, recovery and resource
gates pass, and no known blocker remains.

P4-04h adds a bounded T08 case: an isolated one-shot loopback proxy forwards
the real COMMIT then drops its reply. The dedicated writer reports unknown,
the dedicated verifier confirms one final and one ledger, PostgreSQL persists
the final receipt as UNKNOWN, a fresh reconciliation proof is human confirmed,
and a retry proves ALREADY_PUBLISHED with unchanged counts. The test keeps
the live queue paused and uses the existing backup/resource gates.

Run from the canonical deployment checkout only after same-commit GitLab CI
has passed and the fixed image is deployed. With the queue paused and lab
stopped at its original limits, run `make backup-p4-vertica`, then
`make restore-check-p4-vertica MANIFEST=/absolute/path/manifest.json`.
Use the same fresh manifest for
`make test-p4-runtime-api-lost-ack-vertica MANIFEST=/absolute/path/manifest.json`.
On success, repeat offline backup and isolated restore verification. Inspect
the live queue, lab limit and final/ledger test cleanup. A failure retains the
physical scene for manual reconciliation and must not trigger automatic replay.

## P4-04i3b physical customer staging gate

The `test-p4-customer-stage-vertica` entry runs one approved API Run in a
new isolated PostgreSQL database. It requires a fresh independently verified
Vertica backup, a stopped original 8/16 GiB lab, at least 3 GiB live host
reserve and at least 20 GiB free disk. It temporarily caps the lab at 6 GiB.
The controller consumes one grant, writes the P0 CSV or XLSX through fixed
Hop into a Run-specific staging table, and obtains a separate read-only
two-row verifier receipt. It deliberately does not reserve publication or
write final/ledger. On success it drops only that test staging table and
restores the stopped 8/16 GiB lab configuration. A failure leaves the
physical table for manual reconciliation; it never replays automatically.

After same-commit CI and fixed-image deployment, run `make backup-p4-vertica`
and `make restore-check-p4-vertica MANIFEST=/absolute/path/manifest.json`.
Then run `make test-p4-customer-stage-vertica FORMAT=CSV MANIFEST=/absolute/path/manifest.json`.
Repeat with a fresh backup and
`FORMAT=XLSX`. Verify live dispatch is still paused, the trial connection
remains ACTIVE and the lab is stopped at 8/16 GiB. A passing stage gate is
not a T02 final/ledger pass.
