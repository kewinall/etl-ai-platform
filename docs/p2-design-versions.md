# P2 immutable design versions and API

CI33 succeeded for359e8de42471f988fcc84d7bba7e9df0a5f54027 before this batch.

Migration012 adds immutable design_revisions/design_source_bindings plus independently versioned job design heads. Composite foreign keys bind project/job/requirement revision and project/job/source/contract revision. Historical designs and static field-flow previews are immutable. The API resolves source contracts under project/job authorization; client-supplied preview results are not accepted. Required sources must be represented; unrelated optional sources need not be consumed.

Routes under `/api/projects/{project_id}/jobs/{job_id}/design`:
- GET head with design ETag/version, current revision and blocking reasons.
- POST `/revisions` with requirement_revision_id/design, If-Match and idempotency key.
- GET `/revisions` bounded latest100 and GET `/revisions/{id}`.
- GET `/revisions/{id}/download` checks authorization and canonical design digest before returning fixed JSON bytes.

Save locks the same job row used by requirements/source/review operations. Stale design ETag, changed requirements and changed source contract persist a conflict draft and return409; idempotent conflict replay reuses the same draft (request tracing ID remains request-specific). Immutable revision, source bindings, design head, downstream invalidations, audit and outbox commit atomically. Design changes invalidate S3+ with restart3 and preserve S2 approval; requirement/source changes separately invalidate under existing policies. Current head reports stale requirements/source bindings and newly missing required sources.

Canonical save payload limit1MiB and expanded static preview node limit2MiB are explicit. Static ancestry uses iterative traversal, avoiding recursion failure for long valid graphs. API allows draft design save before S2; subsequent S3 must still require current S2 and trusted applicable evidence. This batch does not enable S3, execute sample previews through HTTP, confirm oracle or deploy runtime.

Verification:
- Unit142 PASS/84 PostgreSQL-dependent skips2.97s; lint/OpenAPI/design-schema/secret PASS.
- PostgreSQL96 PASS51.40s: idempotency/history/immutable bytes, durable conflict drafts, current source/requirements binding, required-source additions, cross-project/job references, provider/revocation denial, concurrent save winner, audit rollback, S2-preserving S3 invalidation and DB composite FK rejection.
- Independent database/new artifact volume restore includes one real saved design revision/binding in parser_recovery schema. Complete schema/table/sequence/blob and dataset fingerprints match; migration rerun passes.
- Existing52 OpenAPI paths structurally unchanged after resolving schema references; four new design paths added. Shared component deduplication accounts for schema ref changes.
- Logs `/tmp/etl-ai-design-versions-unit.log`, `/tmp/etl-ai-design-versions-pg-final.log`. Initial PG run94PASS/1failed due conflict test comparing request_id; corrected to assert durable code/details/draft identity and reran.

Next: immutable testsets/oracles and manual confirmations, supervised trusted sample evaluation receipts, friendly manual design forms and actual S3 review/return. Full P2 installation/LAN/max-file/recovery gates before P3. P1 runtime unchanged; original61IDs preserved.
