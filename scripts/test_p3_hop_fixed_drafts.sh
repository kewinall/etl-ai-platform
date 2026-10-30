#!/bin/sh
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
IMAGE=ais-etl-worker:dev
EXPECTED=sha256:4c61983c5ff19d52615c2c41b6d28454777687ff2d527a2d12b2ed0125e677c4
ACTUAL=$(docker image inspect "$IMAGE" --format '{{.Id}}')
[ "$ACTUAL" = "$EXPECTED" ] || { echo 'Hop 2.12 image digest mismatch' >&2; exit 1; }
DRAFTS=$(mktemp -d /tmp/etl-ai-p3-hop-fixed.XXXXXX)
chmod 0755 "$DRAFTS"
trap 'rm -rf "$DRAFTS"' EXIT
docker run --rm --network host -v "$ROOT/backend:/work/backend:ro,z" \
  -v "$ROOT/scripts:/work/scripts:ro,z" -v "$DRAFTS:/out:rw,Z" -w /work \
  python:3.12-slim@sha256:aa943ce411423c7582288f18707ff66eddcbaeb510502d747a72aeb34f30d159 \
  sh -c 'pip install --quiet -r backend/requirements-dev.lock && PYTHONPATH=/work/backend:/work/backend/tests python scripts/generate_p3_hop_fixed_drafts.py'
for CASE in aggregate dedup join; do
  docker run --rm --pull=never --network none --read-only --memory 1g --cpus 1 \
    --pids-limit 128 --cap-drop ALL --security-opt no-new-privileges:true \
    --tmpfs /tmp:rw,nosuid,size=256m \
    -v "$DRAFTS:/drafts:ro,z" \
    -v "$ROOT/backend/tests/fixtures/hop:/fixtures:ro,z" \
    -v "$ROOT/scripts/run_p3_hop_fixed_draft.py:/probe.py:ro,z" \
    --entrypoint python3 "$IMAGE" /probe.py "$CASE"
done
