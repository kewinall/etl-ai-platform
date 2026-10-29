# P2 XLSX parser validation

Date: 2026-10-29. Scope: source parser core only; no P2 deployment or full-stage acceptance.

The parser reads original OOXML numeric text without binary floating-point conversion, uses a temporary SQLite shared-string index, and validates all selected rows beyond the bounded preview. Worksheet dimension metadata is not trusted. Selected worksheet/header/range, exact column order, missing rows, explicit empty values and NULL follow the source contract. Formula, macro, external relationships, merged data cells, unsafe ZIP paths, DTD/entities, excessive archive expansion and ambiguous native date serials are rejected.

## Capacity experiment

- Exact file size: 100,000,000 bytes, ZIP_STORED.
- Shape: 100,000 distinct 900-character strings, 100,001 shared strings including header; padding fills the remainder to the exact upload limit.
- SHA256: `4c71699ab24e42cb5131603f6923956bb1bf0d2ef0b8348cec90a6edac6623b5`.
- Complete result: 100,000 rows; 3.530804 seconds; peak RSS 57,616 KiB.
- Container: network disabled, 1 CPU, 512 MiB memory limit.
- Host evidence: `.state/p2-xlsx/result.json`, `.state/p2-xlsx/capacity.xlsx`; preflight `.state/evidence/p2-xlsx-preflight.log`.
- This proves the stated synthetic shape, not every possible 100 MB workbook. Production parsing still requires the isolated-process concurrency, timeout and resource gates when upload is integrated.

## Tests and remaining integration

Source type/CSV/XLSX targeted suite: 47 passed. Full checks and database regression logs: `.state/evidence/p2-xlsx-check.log`, `.state/evidence/p2-xlsx-regression.log`. CI must independently verify the committed tree.

Remaining P2 work includes versioned source contracts, resumable upload/finalization, isolated parsing, friendly requirement/source editing, preview and oracle/design review integration. S3–S7 remain unavailable until their respective capability and evidence gates pass.
