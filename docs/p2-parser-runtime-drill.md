# Actual parser container drill

Run with fixed local images after the unit/PG gates:

```sh
sh scripts/test_parser_runtime.sh etl-ai-api:<full-commit> etl-ai-db:<full-commit>
```

The script creates a unique internal network, synthetic trust-auth PostgreSQL database and independent DB/artifact/scratch volumes. It publishes no ports and does not read or replace the current trial deployment record. Success removes only this drill's resources; failure stops its containers and retains its volumes for diagnosis.

Fixture scripts are copied into a temporary helper image through build context. No host bind of the Runner checkout is assumed. CI25 initially failed because `/builds` in the job container was not a Docker-host path; its failed drill112 resources were stopped and retained. The helper-image correction must pass a subsequent same-commit pipeline.

The parser runs the actual API image with production service resource/security settings. Docker inspection verifies nonroot identity, 2GiB/1CPU/32-pid limits, read-only root/originals, separate writable scratch, dropped capabilities and no published ports.

## Assertions

1. A sealed upload remains queued while dispatch is paused.
2. Database and parser container restart preserve the upload; resume produces exactly one valid immutable receipt with the expected digest and row count.
3. Another parser restart does not create another attempt or receipt.
4. A second130MB synthetic source is claimed, then the parser is killed and PostgreSQL restarted.
5. Restarted parser waits for the real60-second heartbeat expiry, enters UNKNOWN and does not reclaim the upload.
6. Stopped-container inspection is fed to the local reconciliation boundary. Old lease heartbeat and completion are rejected. One attempt remains, original bytes are intact, upload is ABANDONED, and no successful validation receipt is fabricated.
7. Explicit resume does not replay the abandoned upload.

GitLab image-build invokes this drill on its own commit images before the image vulnerability gate. This verifies the runtime components and stopped-evidence adapter; full current-release operator CLI, trial deployment/backup/rollback browser acceptance and P2 product flow remain separate gates.

## Initial local evidence (2026-10-29)

The restart/loss/fencing/reconciliation sequence passed against CI24 commit297e8325e5f13b78e2d4f93d3785a0b550f12908. API image sha256:76aace4b7eff0c686063e084244161dabbae7dc52994a0f22a0fb844466c0c19; DB image sha256:cf439e0b931dcc8c92e7699923152c46ae2c35c99cb9ee8b5bbb0ac1ad87fcbb. Output included VALID_ONCE before/after restart and ABANDONED_NO_REPLAY_ORIGINAL_INTACT. The final script also checks the Docker resource/mount assertions; same-commit CI must pass before accepting its batch.
