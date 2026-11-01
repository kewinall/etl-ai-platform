# P4-04l1 P0 T04 header-only source preparation

This batch restores the original `decimal_empty.csv` bytes from the P0
runtime evidence ZIP (bundle SHA-256
`12e3e1ba8df5e9295e8aceeebc2c6ed56844b9ac9bcf63a599198aec442a79ab`).
The 33-byte CSV has only the four-column header and SHA-256
`97258ae4b9351525ae63f10a0482c4991fea0d4fa8b95e1d137b4fae65076dc8`.
The existing source parser and fixed SELECT APPEND draft must preserve a
source row count of zero and bind the original bytes to one staging-only Run.

The PostgreSQL integration test uses the real upload, parse, source
confirmation, design, test set, approval, Run, queue claim, grant consumption
and staging preparation APIs. It requires zero staging verification,
publication attempts and final receipts before physical execution. A changed
source byte must fail the immutable candidate binding. The integration test
is explicitly included in `scripts/test_integration.sh` so same-commit CI
cannot silently skip it.

This preparatory batch does not execute Hop or access Vertica. It does not
accept T04 yet: a later batch must use the dedicated runtime roles to show
Hop output zero, independent verifier zero, no final/ledger row, and safe
reconciliation without replay. The separate all-NULL aggregate and final-row
wrong-type cases remain open.
