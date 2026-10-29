# P2 source contracts

This batch implements versioned source metadata, not file upload or full P2 acceptance. Existing trial deployment remains P1 until the P2 integration gate.

## API

All routes require a current authenticated session and project membership. Mutations additionally require editor/project_admin, CSRF protection and Idempotency-Key. Platform administrators do not bypass business membership.

- POST `/api/projects/{project_id}/jobs/{job_id}/sources`: create a stable source and initial immutable contract revision.
- GET the same path: current sources with contract/digest/version.
- GET `/api/projects/{project_id}/sources/{source_id}`: current source and ETag.
- POST `/api/projects/{project_id}/sources/{source_id}/revisions`: save with If-Match.
- GET the revisions collection or `/{revision_id}`: immutable history.

The contract contains name, description, data_nature, required, format, ordered fields and explicit XLSX range selection. Data nature is user-supplied descriptive text; no sensitivity classification is inferred. CSV uses the approved fixed encoding/delimiter/header semantics. Field type constraints are strict; extra keys and coercion such as string booleans are rejected. Dates use ISO text; decimals require explicit precision/scale. No column reordering or coercion occurs.

If-Match conflicts return409 SOURCE_VERSION_CONFLICT with a durable draft_id. The draft contains source_id and the attempted source_contract. Replaying the same command returns the same draft/result; changed content with the same key is rejected. Authorization is checked before replay.

## Review binding

Source revision UUIDs/digests enter the review snapshot. Creating or changing a source serializes on the job lock shared with review approval, supersedes pending/approved review items, records approval invalidations with SOURCE_CONTRACT_CHANGED and restarts at S2. Historical approvals remain immutable. Audit/outbox/source revision changes commit atomically. Jobs without a source retain the existing P1 snapshot shape.

## Evidence and remaining work

Migration007 enforces project/job/source foreign keys, same-source heads and immutable source revisions. Tests cover invalid metadata, cross-project IDs, revoked membership, direct historical reads, immutable SQL records, idempotency, concurrent edits and durable drafts, atomic outbox failure, stale review pages, new fingerprints and save/approve races.

Local evidence: `.state/evidence/p2-contract-check.log`, `p2-contract-final-unit.log`, `p2-contract-final-pg.log`. PostgreSQL backup/isolated restore checks include source revision content fingerprints. CI must verify the committed tree and images before the next batch.

Next: resumable upload with project/job/source/revision UUID storage, original-byte hash/size verification, single active source version per batch, isolated bounded parser, authorized original download, friendly source/requirements form and remaining design/oracle/S3 acceptance. No upload endpoint or capability is claimed by this batch.
