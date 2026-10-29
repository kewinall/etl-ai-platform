# P2 deterministic sample evaluation and typed oracle comparison

Baseline: approved engineering review4.3/5 and Design v1. CI32 succeeded for25ff415ba37955964338e20ba6d955b735ad2ace before this batch.

`design_evaluation.evaluate` validates the static spec, then normalizes explicitly supplied typed samples against exact source contracts. It implements SELECT/rename, explicit CAST/decimal rounding, AND predicates with NULL non-match, Unicode scalar sorting with independent NULL placement, dedup with explicit NULL/tie policy, COUNT_ROWS/COUNT_NON_NULL/SUM/MIN/MAX and cardinality-checked LEFT JOIN. No arbitrary SQL, expression, subprocess, network or database write is exposed.

- Exact decimal/int64 JSON strings remain exact. SUM uses160-digit arithmetic context, then validates declared output precision/scale/int64 bounds. Default cast rounding rejects loss; HALF_UP/HALF_EVEN require explicit design rule. NULL/empty/space/literal backslash markers remain distinct and are not decoded twice.
- Grouped zero input returns zero groups; ungrouped zero input returns one row with count0 and other metricsNULL. MIN/MAX/SUM ignore NULL and all-NULL staysNULL.
- JOIN ignores NULL keys; declared uniqueness is checked over non-NULL keys. Duplicate right keys fail ONE_TO_ONE/MANY_TO_ONE, duplicate left keys fail ONE_TO_ONE/ONE_TO_MANY. No arbitrary first match. Dedup checks every within-group ordering tie, even below the winning row, and rejects unresolved ties.
- Final target type/nullability/length/UTF8-byte/precision checks reject the entire sample result; no truncation. Errors report node/field/row where available without raw cell values.
- Output binds design/static preview/sample/output/result digests and node row counts. `sample_only=true`, `execution_ready=false` remain explicit.

`compare` validates both expected and actual against target types. Default typed multiset keeps duplicate multiplicity; ordered mode compares positions and reports at most20 mismatch locations plus full mismatch count. Decimal canonicalization is exact; datetime comparison uses instants, including DST offsets. A PASS never sets `oracle_confirmed`; human confirmation must be persisted by the later governance API.

Preview budgets are separate from approved500MB CSV/100MB XLSX full-file limits: combined source samples1MiB, each intermediate/output1MiB, cumulative intermediate32MiB and5-second checked budget. Comparison accepts up to2MiB combined expected/actual but each normalized side1MiB. Exceeding a budget is an explicit error, never a partial success. These in-process checks are not an OS isolation boundary; integration must enforce caller permissions/request limits and appropriate worker supervision before exposure. Full-file execution/verifier remains P4.

Evidence: focused61 tests PASS0.34s; full unit140 PASS/76 PostgreSQL-dependent skips2.61s in `/tmp/etl-ai-design-evaluation-unit-final.log`; ruff/secret PASS. Cases include approved customer north1/south2 (wrongCOUNT_ROWS fails), exact38-digit decimal/null/zero groups, all predicates, UnicodeBMP/supplementary order, numeric sort, JOIN cardinality, ties, explicit rounding, INT64 overflow, target constraints, typed duplicate/order comparison, timezone/DST, invalid Unicode and input/expansion/time budget failures. Initial full-unit invocation lacked host scripts; corrected existing backend/scripts/contracts container mount layout and reran successfully.

No new API/migration/UI/deployment; S3–S7 remain unavailable. Next: immutable design/testset/oracle versions with project/source/revision binding, manual confirmation and trusted evaluation evidence; friendly design/coverage/sample/oracle forms and real S3 review/return. Full P2 installation/LAN/max-file/recovery gates remain before P3.
