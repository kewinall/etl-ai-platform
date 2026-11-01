# P4-04h P0 T01–T10 平台重驗對照

Source of truth: WS-0059 P0 runtime report at commit
`1e5cbcbf39c9af18b38072b7df2d23f9ec4adeb2`. The P0 results establish
the required oracle; they are not credited as new-platform results. A passing
P3 Hop component probe is also insufficient to claim a full API Run.

| Case | P0 oracle | Current new-platform evidence | Remaining platform gate |
|---|---|---|---|
| T01 | Versions and no collisions; runner/verifier least privilege and 42501 denials | P4-04k dedicated runner/verifier JDBC matrix: eight actual 42501 denials, 26 grant/access checks, P0 counts and P4 object/grant inventory unchanged; pre/post offline backups independently boot-restored, lab returned stopped 8/16 GiB | Bounded T01 dedicated-role privilege gate passed; retain image/name and backup inventory in final P4 comparison. Live dispatch remains off until all other gates close. |
| T02 | CSV/XLSX 1 north, 2 south; reject false COUNT_ROWS answer | P4-04i4d approved CSV/XLSX API Runs each passed physical two-row final plus one ledger, independent verifier, duplicate block and human reconciliation. P4-04j4/j4b altered north to two after Hop; both formats were rejected before staging receipt or publication, final/ledger stayed zero. Earlier failed scenes are retained and not credited. | Isolated approved platform Run oracle passed; preserve these proofs in final P4 inventory. Live dispatch remains off until other P4 gates close. |
| T03 | Exact decimal/NULL/empty/escape/Unicode readback and codepoint order | P4-04j3 approved P0 CSV/XLSX API Runs each wrote five exact decimal/NULL final rows and one ledger, independently verified with duplicate block, reconciliation and cleanup | Complete empty/escape/Unicode raw-string, aggregate and codepoint order cases |
| T04 | Zero rows, all-NULL group, wrong final type rejected with no final/ledger | P3 negative source probes; P4 fixed one-row Run | Full API Run negative cases, including no final/ledger and nonzero Hop exit |
| T05 | Rollback between final and ledger leaves both zero | P4-04c5 test using P0 test role; P4-04g interrupted runtime writer proves uncommitted rollback | Dedicated runtime rollback-before-ledger fault in integrated API Run or fixed physical contract |
| T06 | Same batch/revision/job alias never duplicates; PK and scope UNIQUE 23505 | P4-04e9 dedicated runtime duplicate returns ALREADY_PUBLISHED; P4-04f/g immutable contract | Cross-revision/job alias mapping and actual unique-constraint rejects on new platform |
| T07 | Two JDBC writers contend for guard; one final/ledger | P4-04c5 P0-role physical race; P4-04e9 dedicated fencer waits old writer | Dedicated runtime writer/ writer race with API-bound scope |
| T08 | COMMIT ACK lost after commit; UNKNOWN, independent committed proof, zero replay | P4-04h dedicated-role approved API Run physical test passed: lost ACK, independent committed proof, human confirmation, duplicate block and zero replay | Preserve the P4-04h evidence in final P4 inventory |
| T09 | Stale transaction blocks successor; stop old writer, uncommitted rows vanish | P4-04g dedicated runtime API Run UNKNOWN/absent, stale worker fenced and HOP blocked | Dedicated writer/ writer guard race plus session clearance on new platform |
| T10 | Lab and legacy state restored, no unrelated service change | P4-04f/g pre/post backups, independent restores, original lab 8/16 stopped | Final P4 inventory against preflight, image/port/name/volume and protected source hashes |

The runtime publisher has pinned synthetic, customer-count and P0 decimal
profiles. The P4-04j3 decimal final program and receipt are restricted to the
original five-row, four-column P0 CSV/XLSX bytes and `etl_ai_p4_decimal.raw_rows`.
Passing staging alone does not establish a final/ledger result. Keep live dispatch off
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
