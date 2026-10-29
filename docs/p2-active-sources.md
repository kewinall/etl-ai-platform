# Explicit active source versions

Migration011 adds one active selection per project/source/business_date/batch_code and an immutable selection history. Composite database foreign keys bind the selected upload to the same project, job, source and batch; it must have a validation receipt. The service additionally checks VALID status, successful receipt and current source contract revision.

An editor/project administrator explicitly selects an uploaded version. Uploading or parsing a replacement does not silently replace the selected version. If-Match uses the per-source/batch selection version (`"0"` initially); job-level transaction locking serializes concurrent choices with contract/review changes. Idempotency replays the original outcome and rejects changed requests. Selection, history, downstream invalidation, audit and outbox commit together.

## API

- POST `/api/projects/{project}/sources/{source}/active-upload`: JSON business_date, batch_code, upload_id; If-Match and Idempotency-Key.
- GET same path with business_date/batch_code query: current selection and ETag (`null`, ETag0 when absent).
- GET `/sources/{source}/selection-history`: authorized immutable history for the specified batch.
- GET `/jobs/{job}/source-readiness`: required-source presence, current-contract validation and fixed selected-source snapshot/digest.

Readiness distinguishes BLOCKED_NO_SOURCE, BLOCKED_MISSING_SOURCE, BLOCKED_SOURCE_VALIDATION and READY_FOR_MANUAL_START. Valid header-only zero-row inputs qualify; absent optional inputs do not block. No query/selection creates execution tasks. READY_FOR_MANUAL_START describes source arrival only, not completed S3/S4 qualification. Execution capability remains unavailable.

Dataset changes invalidate matching batch S4–S7 reviews and append semantic restart4 invalidations. S2/S3 approvals remain intact. Unscoped historical downstream snapshots are conservatively invalidated. Source contract changes retain the existing S2 restart behavior; old active selections become blocked until a newly validated version is explicitly selected. Future execution grants must bind/recheck this dataset snapshot, not just the job revision.

## Tests and remaining scope

Real PostgreSQL/API tests cover missing/valid/empty/optional inputs, explicit replacement, same-key replay, stale choice and concurrent choices, cross-project/source/batch rejection, source-owner write denial/revoked read denial, changed contract refusal, immutable history, atomic rollback and preserved S2 approval. Synthetic downstream review rows test scoped S4 invalidation only; the public S4 endpoint still rejects as not ready. Full UI, dataset-bound grants, complete P2 design/oracle/S3 acceptance and nonempty selection-history recovery drill remain pending.
