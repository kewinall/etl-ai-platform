# P4-04e6 fixed runtime publication contract

The immutable publication plan now chooses exactly one destination pair:

| Staging schema | Final target |
|---|---|
| `etl_ai_p4_trial` | `synthetic.copied` |
| `etl_ai_p4_stage` | `etl_ai_p4_synthetic.copied` |

The contract rejects a mixed staging/verifier identity, target alias, changed
manifest, changed plan digest, or a mismatch between the stored verifier
program/image digests and the independent receipt. The runtime contract still
requires the same fixed synthetic one-row oracle and one immutable batch key.

This batch only reserves a PostgreSQL publication attempt. The current host
final writer and independent final verifier remain limited to the isolated P0
test destination, so a runtime final write remains blocked. Live P4 flags and
queue remain off until the dedicated final writer, verifier, reconciliation,
physical platform run, and P0 T01–T10 revalidation pass.
