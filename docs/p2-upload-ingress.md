# P2 original-byte upload ingress

Scope: resumable ingress and original-byte sealing only. Sealed uploads remain QUEUED for the parser; they are not validated/active sources or executable ETL input. No P2 trial deployment in this batch.

## API contract

POST `/api/projects/{project_id}/sources/{source_id}/uploads` accepts contract_revision_id, business_date (YYYY-MM-DD), batch_code, filename, filename_confirmed, size_bytes and lowercase SHA256 digest. Filename is display-only; a mismatch with source_id_YYYYMMDD_batch_code.csv/xlsx requires explicit confirmation. UUID hierarchy under the artifact volume controls storage.

PUT `/api/projects/{project_id}/uploads/{upload_id}/chunks/{offset}` accepts application/octet-stream, 1–524288 bytes. Offset must match durable received_bytes. Identical retries do not append again; differing content at the same offset fails. GET the upload for durable resume position; GET the source uploads collection for history. Nginx's existing request size limit can carry these chunks without accepting an entire500MB request.

POST `.../finalize` with JSON `{}` verifies contiguous chunk hashes, full size and digest, then seals an immutable original and enters QUEUED. POST `.../cancel` cancels unfinished ingress. All commands require Idempotency-Key. The source contract must still be current at finalization. GET `.../download` rechecks project access and complete raw-file integrity, then streams the fixed original; it cannot download a partial upload.

## Permissions and limits

New eligible role source_owner (資料提供者) permits uploads without requirement editing authority. Editors/project administrators also upload; only the creator or project administrator mutates an existing upload. Platform administrators have no business bypass. Current session, Origin and CSRF apply, including binary PUT. Only the exact chunk route accepts octet-stream; other mutation routes remain JSON-only.

One UPLOADING record globally, protected by transaction lock/unique index. Idle120s and absolute30min limits are enforced; expired records no longer hold the slot when a new upload begins. CSV max500,000,000 bytes/XLSX max100,000,000 bytes. Chunks and original use UUID keys, exclusive creation/fsync, read-only completed files. Failed transactions never publish a new sealed original; orphan files remain for diagnosis and later retention handling.

## Recovery and verification

Migration008 binds project/job/source/contract IDs, preserves upload identity and immutable chunk metadata. Recovery manifests verify all registered source objects; artifact archive validation allows only the exact sources/project/job/source/upload/object UUID hierarchy alongside existing project/artifact paths.

Local checks: lint/type/OpenAPI/build;70 unit tests;68 actual PostgreSQL tests running as UID10001. Integration creates an independent restored database and a separate restored artifact volume, compares source original/chunk SHA256 manifests and source revision fingerprints. Passed. Logs `.state/evidence/p2-upload-check.log`, `p2-upload-final-unit.log`, `p2-upload-restore-pg.log`. Cases include resumable offsets, same-key/same-offset mismatch, missing bytes, digest mismatch, source contract changes, global concurrency, idle/absolute expiry, direct download/revocation, cross-project IDs, CSRF/Origin, immutable SQL records, atomic seal audit failure, corruption and recovery path rejection.

## Next batch

Implement isolated parser with approved2GiB RAM/15min wall/8GiB scratch/concurrency1, durable claim/restart handling, validated result and explicit active source version per batch. Then friendly UI, actual browser upload/restart/capacity tests, source readiness, deterministic design/oracle/S3 review and fullP2 gate. This ingress batch does not claim those capabilities.
