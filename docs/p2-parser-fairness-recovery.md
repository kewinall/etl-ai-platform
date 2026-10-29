# P2 parser fairness, authority and recovery evidence

CI30 succeeded for552557cba13bd7313d5640b9e55dd3237c95b3bf before this batch.

- Two projects each queue two uploads; observed dispatch A1/B1/A2/B2 proves project rotation and project-local FIFO. Scheduling test deliberately returns invalid results and does not fabricate successful parser evidence.
- Membership removal, account disable and eligible-role removal are tested while queued and while RUNNING. Claim precheck and finish recheck reject changed authority; all six cases persist INVALID/UPLOAD_AUTHORITY_CHANGED, no active source and no stuck slot.
- A separate parser_recovery schema is seeded through real authenticated APIs with two sources files, actual restricted-child parsing receipts and two selections of the same source/batch. The full database is dumped and restored to a new database; blobs are copied to a distinct volume. Restored migrations remain idempotent. All table/sequence/schema/artifact/source-byte manifest hashes and dataset digest match. Two completed attempts, two receipts, one current selection, two history entries, zero ETL queue tasks and READY_FOR_MANUAL_START/automatic_start=false are asserted after restore.

Local evidence: /tmp/etl-ai-parser-fair-recovery-final.log:88 PostgreSQL tests PASS45.42s; original source bytes/chunks independent volume PASS; database restore PASS; nonempty parser/selection/dataset restore PASS. Ruff and secret checks PASS. First fixture run expected201 for a selection update; corrected expected200 and reran complete integration/recovery. No application code or schema change in this batch.

This is isolated recovery proof, not a deployed restic/NAS/RPO/RTO acceptance. P1 runtime remains unchanged. Pending: HTTP LAN/max-size upload browser proof; deterministic design/preview/requirements coverage/testsets/oracle/S3; full P2 install/deployment/restart/backup/rollback gate before P3. S3–S7 remain unavailable.
