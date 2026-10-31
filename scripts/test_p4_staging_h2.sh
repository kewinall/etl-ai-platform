#!/bin/sh
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
IMAGE=sha256:4c61983c5ff19d52615c2c41b6d28454777687ff2d527a2d12b2ed0125e677c4
ACTUAL=$(docker image inspect ais-etl-worker:dev --format '{{.Id}}')
[ "$ACTUAL" = "$IMAGE" ] || { echo 'Hop 2.12 image digest mismatch' >&2; exit 1; }
BUNDLE=$(mktemp -d /tmp/etl-ai-p4-staging.XXXXXX)
chmod 0755 "$BUNDLE"
trap 'rm -rf "$BUNDLE"' EXIT
docker run --rm --network host -e P4_OUT_UID="$(id -u)" -e P4_OUT_GID="$(id -g)" \
  -v "$ROOT/backend:/work/backend:ro,z" \
  -v "$ROOT/scripts:/work/scripts:ro,z" -v "$BUNDLE:/out:rw,Z" -w /work \
  python:3.12-slim@sha256:aa943ce411423c7582288f18707ff66eddcbaeb510502d747a72aeb34f30d159 \
  sh -c 'pip install --quiet -r backend/requirements-dev.lock && PYTHONPATH=/work/backend:/work/backend/tests python scripts/generate_p4_staging_probe.py'
for CASE in csv xlsx bad_type customer_csv customer_xlsx; do
  PYTHONPATH="$ROOT/scripts" python3 -c 'from hop_sandbox import resource_gate; resource_gate()'
  docker run --rm --pull=never --network none --read-only --memory 1g \
    --memory-swap 1g --cpus 1 --pids-limit 128 --cap-drop ALL \
    --security-opt no-new-privileges:true --user 10001:10001 \
    --tmpfs /tmp:rw,nosuid,nodev,size=512m,uid=10001,gid=10001,mode=0700 \
    -v "$BUNDLE:/bundle:ro,z" \
    -v "$ROOT/backend/tests/fixtures/hop:/fixtures:ro,z" \
    -v "$ROOT/scripts/run_p4_staging_h2.py:/probe.py:ro,z" \
    --entrypoint python3 "$IMAGE" /probe.py "$CASE"
done
