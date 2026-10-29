# Explicit parser reconciliation

This local operator entrypoint is for a managed parser service, after inspecting an UNKNOWN attempt. It is not an HTTP endpoint and does not accept caller-supplied container evidence.

```sh
python3 scripts/parser_reconcile.py --attempt <attempt-uuid> --epoch <epoch> --operator <active-admin-uuid> --reason '<inspection findings, at least 10 characters>'
```

The operator UUID must identify an active platform administrator and is recorded in audit. The command uses the same operations lock as deployment/recovery, pauses dispatch, stops the parser service, and reads Docker state for every container labelled with this project and parser service. Missing containers, running/restarting containers, nonzero PIDs or incorrect ownership fail closed. The current release must explicitly contain the parser service; P1 runtime is rejected unchanged.

Inside one PostgreSQL transaction, the exact UNKNOWN attempt/epoch and paused control are rechecked. The attempt and sealed upload become ABANDONED, with a local-host audit event, stopped-container evidence digest and transactional notification. No validation receipt is invented. Original bytes remain immutable/downloadable subject to authorization. Dispatch remains paused; this command never resumes or requeues work. Repeated or stale reconciliation is rejected. A new parse requires a deliberate new upload after the incident is understood.

Migration010 extends sealed-upload states with ABANDONED; the existing CANCELLED state remains reserved for unsealed uploads. Historical migrations are unchanged.

## Verification scope

Database tests cover pause/stop proof/epoch gates, duplicate rejection, old-worker fencing, retained original download and absence of automatic replay. Pure host tests cover evidence extraction and refusal of missing, foreign, running, nonzero-PID and restarting containers. These are not a full runtime reconciliation drill: dedicated parser service deployment and real process-loss drill remain required before P2 acceptance.
