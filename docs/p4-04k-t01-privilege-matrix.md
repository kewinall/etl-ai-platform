# P4-04k P0 T01 dedicated-role privilege matrix

The existing P4 schema check compares the complete catalog grant set and
performs 26 allowed/denied operations. This batch adds a fixed JDBC probe
which requires the actual SQLSTATE `42501` for five runner denials (CREATE,
DELETE, TRUNCATE, ledger UPDATE and P0 read) and three verifier denials
(final INSERT, ledger INSERT and P0 read). Each command runs in a transaction
which is rolled back. The host compares the P4 table and grant catalogs and
the four P0 table counts before and after. A mismatch fails the batch.

The probe accepts only dedicated trial credentials from the private host
store, passed over stdin. It uses the pinned Hop/JDBC image in the stopped
lab's temporary network namespace without a Docker socket, write mount or
new listener. It does not enable live dispatch, use P0 role credentials, or
replay any ETL. A failed probe retains the failure evidence for investigation.

After same-commit CI and fixed-image deployment, take a new offline Vertica
backup and independently boot-restore it. With the queue paused, the lab
stopped at original 8/16 GiB limits, at least 6.5 GiB available memory and
20 GiB free disk, run `make provision-p4-runtime-schema`. Require
`sqlstate_42501_denials=8`, `protected_inventory=UNCHANGED`, the existing
grant/access checks, the 3 GiB live memory floor and final stopped 8/16 GiB
state. Take another offline backup and independently boot-restore it, then
compare P0 counts and the protected container/name/port/volume inventory.

This closes only the bounded T01 privilege case. Other P0 oracle cases need
their own new-platform evidence before P4 can be accepted.
