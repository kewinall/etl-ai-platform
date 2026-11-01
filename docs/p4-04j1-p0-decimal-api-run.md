# P4-04j1 P0 decimal source and approved API Run

This batch imports the original P0 `decimal.csv` and `decimal.xlsx` bytes as
synthetic acceptance fixtures. Their SHA-256 hashes are pinned in
`test_p4_p0_decimal_bind.py`. Both parse to the same five complete rows with
`row_id`, nullable `group_id`, exact `DECIMAL(18,2)` `amount`, and `INT64`
`quantity`. Row A2 has NULL amount, row A5 has NULL group, and the remaining
values preserve the original decimal scale.

The fixed P3 APPEND candidate now binds all four approved output fields to a
Run-specific staging table. A source-byte or target change is rejected before
the write boundary. The PostgreSQL integration test sends the original bytes
through upload, parser, source-owner confirmation, design and test-set oracle,
S2–S4 review, one-time Run issuance, queue claim, grant consumption, and the
immutable staging bundle. A separate case leaves the Run queued and proves
that no grant or stage attempt has been consumed.

This is a prerequisite for T03, not a Vertica publication result. The current
runtime stage schema still accepts only the two-column synthetic and customer
profiles, so live dispatch remains paused. The next batch must add a pinned
four-column stage profile, dedicated target table, independent five-row
verifier, final/ledger writer, and physical CSV/XLSX readback before claiming
the P0 decimal oracle on the new platform.
