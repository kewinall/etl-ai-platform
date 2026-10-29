# Friendly requirements and source contract forms

Requirements now default to natural-language objective/output fields and source names/column names, with advanced JSON collapsed. Editing preserves unknown spec keys and existing revision/If-Match/idempotency/conflict-draft behavior. Incompatible advanced structures remain intact and explicitly require advanced editing rather than silent conversion.

The source specification panel calls the real versioned source API. It supports ordered typed fields, nullable/length, exact decimal precision/scale, datetime timezone, CSV and XLSX worksheet/header/end-row coordinates, required/optional sources, description and data nature. Editors/project admins can create/save; other project readers see current contracts. Existing hidden field parameters remain preserved when a field type is unchanged. Backend authorization remains authoritative.

The explicit copy-to-requirements button replaces source names/columns in the unsaved requirement buffer, requiring the user to save a new job revision. Saving source contracts alone does not silently rewrite requirements. Contract conflicts retain the form, preserve the server draft, show the latest contract and require explicit adoption of its version before retrying.

Browser acceptance exercises natural-text creation without JSON, source contract creation and two-tab contract conflict/recovery, then actual requirement review, keyboard operations, 1280/390 widths, expired-session buffer retention and job-revision conflict retention. Advanced JSON remains available for the latter regression tests. AI parsing, file upload UI and full P2 design/oracle/S3 acceptance remain pending; the page states AI is unavailable.

This batch is not deployed to the trial runtime. Existing P1 delivery remains until the later P2 installation/backup/browser acceptance gate.
