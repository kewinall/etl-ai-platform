# P4-04e9 dedicated runtime physical primitives

`make probe-p4-runtime-final MANIFEST=/absolute/path/manifest.json` is a
one-shot physical Vertica test. It accepts only a recent verified offline
backup, a stopped lab at its original 8 GiB memory / 16 GiB memory+swap
limits, a paused idle platform, the canonical deployment checkout, exact
dedicated-role grants, and adequate host memory and disk. It starts only
`vertica-lab` at the approved temporary 6 GiB limit, on a new internal
network, and stops it and restores its limits even on failure.

The probe provisions two fresh synthetic Run staging tables with the fixed
schema and role grants. The dedicated runner inserts one exact decimal source
row. The fixed final writer commits one final row and one ledger row in a
single transaction; a separate read-only verifier confirms both; a repeated
writer call returns `ALREADY_PUBLISHED`. A second Run proves an unfenced
zero-row observation is rejected. Its writer is held after an uncommitted
final insert while the dedicated fencer waits on the same guard. After the
old writer is stopped, the fencer commits, the separate read-only absent
verifier proves zero final and ledger rows, and a later writer call returns
`FENCED`. The probe then deletes only its own synthetic rows and tables,
restores the guard generation, and verifies the original empty baseline and
grant catalog. A failure retains the physical data scene for manual review.

Before this probe, run `make backup-p4-vertica` and
`make restore-check-p4-vertica MANIFEST=...` against that new backup. After a
successful probe, repeat the offline backup and isolated restore check.
The P0 credentials are never read. This test is a physical prerequisite,
not a complete platform API Run. Queue dispatch and live P4 flags remain off
until the actual integrated Run, P0 T01–T10 revalidation and recovery gates
all pass.
