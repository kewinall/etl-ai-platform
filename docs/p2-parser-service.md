# Parser service and maintenance integration

The release Compose definition adds a parser using the same fixed API image, nonroot UID10001, read-only root and original-artifact mount, internal network, no capabilities, no-new-privileges, 1 CPU/2GiB memory/32 processes. The controller alone has DB access; the child retains Landlock/seccomp and sanitized environment. No HTTP port is published.

`parser_scratch` is an independent disk volume, not memory-backed scratch. The existing trusted parser enforces an SQLite page cap reserving64MiB within8GiB for metadata/config/results; it is not a filesystem quota. Before work the controller requires an empty scratch directory and at least8GiB free space. Interrupted scratch is retained and causes UNKNOWN, requiring operator inspection. No automated removal of incident evidence occurs. Original files never reside in scratch.

Release registration maps parser to the exact API image digest. Smoke checks include parser for releases that declare it. Deployment creates/owns the dedicated volume, initializes its nonroot permissions and budgets an additional2GiB. Backup stops all declared writers after dispatch pause; restored releases obtain fresh scratch rather than backing up temporary parsing data. Rollback stops the source release parser and preserves original volumes. Old P1 release service lists continue to work without a parser or scratch volume.

## Verification scope

Compose syntax, writer selection and new/old volume transitions are tested. PostgreSQL parsing/receipt/reconciliation and restore regression are rerun, including retained crash scratch. Actual deployed service limits, process restart/loss and local-host reconciliation need an isolated runtime drill before deployment or full P2 acceptance. P1 runtime remains unchanged during this batch.
