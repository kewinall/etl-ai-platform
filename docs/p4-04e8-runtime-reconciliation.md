# P4-04e8 runtime UNKNOWN reconciliation

The trusted reconciliation bridge now returns the immutable staging schema
alongside an UNKNOWN Run scope. That schema selects fixed, digest-pinned
programs. The isolated P0 route retains its own credentials and tables; the
runtime route reads only the dedicated `etl_ai_trial_fencer` and
`etl_ai_trial_verifier` host secrets. The runtime Host checks lab identity,
internal network and the full dedicated-role grant catalog before probing.

For a committed observation, the old writer container must be absent and the
separate read-only verifier must prove exactly one matching final row and one
ledger row. For an absent observation, the dedicated fencer serializes on the
same guard used by the writer, commits a permanent Run fence, and only then
does a separate read-only verifier prove zero final and ledger rows. The
PostgreSQL observation stores the exact verifier and fencer program digests
selected by the immutable publication contract. It keeps the HOP slot in
UNKNOWN until a human confirms a fresh proof. No path replays the writer.

The runtime stage still has no physical end-to-end platform Run proof. Live
P4 flags and queue remain off until isolated physical positive and negative
cases, verified pre/post backups, P0 T01–T10 platform revalidation, and
recovery gates pass.
