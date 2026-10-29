# P2 versioned design contract and static preview

Baseline: approved engineeringreview sections3/4.3/5/11. CI31 succeeded for35b26696859bbc32dfb25499aacfcc4ee5c4dc1f before this batch.

`backend/app/design_contract.py` defines structured Design v1 and discriminated SELECT, CAST, FILTER(AND), SORT, DEDUPLICATE, AGGREGATE and LEFT_JOIN rules. `contracts/design-v1.schema.json` is generated from the same models; make check and GitLab backend gate reject drift. Unknown operations/attributes do not become executable expressions. One or two UUID-bound sources, a single APPEND target and REJECT_BATCH error policy preserve R1 scope.

Static preview resolves source contracts supplied by an authorized caller, checks exact revision IDs, unique node identities, topological dependencies, live output ancestry, requirement coverage, field existence/order/types, count/sum/min/max result contracts, explicit dedup tie policy and compatible join keys. LEFT JOIN nullable right outputs are explicit; indirect self-join and multiple joins are refused. Flow nodes, mapping/rules, coverage, target, design digest, source contract digest and preview digest derive from this one spec. Target nullability/capacity and join cardinality/dedup ties/overflow remain runtime gates; static validation never marks execution ready.

Internal typed literals preserve NULL, empty string, spaces and literal backslash markers without a second decode; decimals/INT64 use exact strings, booleans require JSON booleans, floats are rejected. Sorting semantics remain Unicode scalar order; runtime evaluation will implement approved SQL-like NULL comparison/grouping and exact arithmetic, not arbitrary SQL or Python expressions.

Verification:32 focused tests cover customer COUNT_NON_NULL design, all operation families, dependency/field/coverage/source/target rejection, alias self-join, arbitrary expression refusal, internal marker preservation and38-digit decimal precision. Ruff/schema drift/secret checks pass. Pure static module only: no migration/API/frontend capability/deployment in this batch. S3–S7 remain blocked.

Next integrate deterministic data preview and typed oracle comparison; persist immutable design/testset/oracle versions with project authorization, source/revision binding and conflict/idempotency controls; expose manual design/coverage/oracle forms and actual S3 review/return only with trusted preview proof. Preserve full P2 gate before P3. HTTP LAN/max-size upload and deployed recovery remain pending.
