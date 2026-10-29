# P2 durable parser controller (partial milestone)

Migration 009 adds a single persistent RUNNING/UNKNOWN slot, fenced attempts and immutable validation receipts bound to the original upload digest/size and source contract revision. Claim serializes through the maintenance control lock; project scheduling uses last dispatch and upload creation order. The trusted controller invokes the restricted child parser. HTTP exposes an authorized receipt read, never worker credentials.

Expired heartbeat becomes UNKNOWN and retains the slot. No automatic retry or release occurs. Maintenance pause counts parser attempts; resume rejects unresolved parser work. Contract/authorization are checked both before parsing and when recording results. Infrastructure failure produces UNKNOWN, not a misleading data-quality failure. Receipt, upload state, audit and outbox commit together.

## Verification (2026-10-29)

- `ruff check --no-cache backend scripts`: PASS.
- Isolated PostgreSQL integration: 73 PASS, including five new controller cases.
- Actual restricted child produced a durable VALID receipt from a sealed CSV.
- Concurrent claims allow only one owner; a 61-second expired heartbeat prevents old-owner completion and new dispatch.
- Wrong digest rejected; injected audit/outbox failure rolls back receipt and upload status; retry succeeds without partial persistence.
- Source revision change during parsing invalidates the result; unauthorized receipt reads rejected; receipt update rejected by database trigger.
- New database migration/restore and independent original/chunk volume restore: PASS.

## Remaining before deployment / full P2 acceptance

Explicit operator reconciliation of UNKNOWN, dedicated parser service/resources and maintenance service wiring, fair scheduling/revocation/restart coverage, receipt restoration evidence, active batch source selection, friendly source/spec UI, design/oracle and S3 governance. This batch does not deploy P2 or enable S3–S7. Existing P1 runtime is unchanged.
