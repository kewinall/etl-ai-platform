# P4-04j2 P0 decimal physical staging gate

The runtime accepts only the original P0 `decimal.csv` and `decimal.xlsx`
digests for this profile. The approved APPEND Run must target
`aiserver_trial/etl_ai_p4_decimal.raw_rows` with the four fixed output fields:
`row_id STRING`, nullable `group_id STRING`, nullable `amount DECIMAL(18,2)`,
and `quantity INT64`. Source row count must be five.

The trusted host provisions one Run-specific table in `etl_ai_p4_stage` with
`VARCHAR(4000), VARCHAR(4000), NUMERIC(18,2), INT` columns. The dedicated
runner can insert; the dedicated verifier has read-only access; the fencer
cannot read or write the stage table. A separate fixed Java verifier reads
all five rows and checks each ID, group, exact decimal value, NULL, and
quantity. Its source SHA-256 is pinned in both the host runner and API receipt
validator. The receipt remains an external `UNKNOWN` staging observation;
no final table or ledger write is authorized in this batch.

After a fresh independently restored Vertica backup and resource check, run
from the canonical deployment checkout:

```bash
make test-p4-decimal-stage-vertica FORMAT=CSV MANIFEST=/absolute/path/to/verified-vertica-backup.json
make test-p4-decimal-stage-vertica FORMAT=XLSX MANIFEST=/absolute/path/to/verified-vertica-backup.json
```

Use a fresh verified backup before each physical run. The isolated test
cleans only its own stage table on success and verifies the privilege matrix,
PostgreSQL receipt, absence of final/ledger rows, host memory floor, and lab
return to the original stopped 8 GiB / 16 GiB limits. On failure it retains
the failure scene for independent reconciliation; it never retries Hop.

This stage result does not close P0 T03. The decimal final/ledger writer,
independent committed final readback, string/aggregate oracles, and T04
negative cases remain for later verified batches.

The first CSV physical attempt was refused before stage creation because the
isolated `FixtureGate` did not yet allow `p4_decimal_stage`. The lab returned
to its original stopped limits. The post-failure offline archive
`8f15af30cb4141e49b4bcc51f96697df` booted in an independent no-network
clone with baseline counts `[9,7,10,6,2,0,0,0,0]`, matching the pre-attempt
backup. The isolated gate allowlist was then corrected and covered by a
regression test. This failed attempt is not counted as a staging pass.
