#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
run_id="etl-ai-p3-live-$$"
cleanup() {
    result=$?
    rm -f "/tmp/$run_id.log"
    docker rm -f "$run_id-db" >/dev/null 2>&1 || true
    docker network rm "$run_id" >/dev/null 2>&1 || true
    docker image rm "$run_id-test" >/dev/null 2>&1 || true
    exit "$result"
}
trap cleanup EXIT INT TERM
# Only synthetic inputs cross this read-only socket. The database is disposable,
# has no published port, and never joins the trial application's network.
controller=$(docker ps -q --filter name='^etl-ai-trial-ai-controller-1$')
test -n "$controller"
socket_volume=$(docker inspect "$controller" --format '{{range .Mounts}}{{if eq .Destination "/run/etl-ai-model"}}{{.Name}}{{end}}{{end}}')
test -n "$socket_volume"
db_image=$(PYTHONPATH=scripts python3 -c 'from trial_ops import current; print(current()["release"]["images"]["db"])')
docker build --pull=false -f backend/Dockerfile.test -t "$run_id-test" backend >/dev/null
docker network create --internal "$run_id" >/dev/null
docker run -d --name "$run_id-db" --network "$run_id" --network-alias db \
    --memory 768m --tmpfs /var/lib/postgresql/data:rw,size=512m \
    -e POSTGRES_HOST_AUTH_METHOD=trust -e POSTGRES_DB=etl_ai_p3 "$db_image" >/dev/null
i=0
until docker exec "$run_id-db" pg_isready -U postgres -d etl_ai_p3 >/dev/null; do
    i=$((i+1)); test "$i" -lt 30; sleep 1
done
docker run --rm --network "$run_id" --memory 1g --pids-limit 64 --user 10001:10001 \
    --cap-drop ALL --security-opt no-new-privileges:true --read-only \
    --tmpfs /tmp:rw,nosuid,nodev,size=64m \
    -v "$socket_volume:/run/etl-ai-model:ro" \
    -e ETL_AI_LIVE_MODEL=1 \
    -e ETL_AI_DATABASE_URL=postgresql://postgres@db/etl_ai_p3 \
    "$run_id-test" pytest -q -s -p no:cacheprovider tests/test_ai_live_queue.py > "/tmp/$run_id.log" 2>&1 || { cat "/tmp/$run_id.log"; exit 1; }
cat "/tmp/$run_id.log"
PYTHONPATH=scripts python3 - "/tmp/$run_id.log" <<'PY'
import json
import re
import sys
from uuid import uuid4
from trial_ops import STATE, current, now, private_json
lines = open(sys.argv[1], encoding='utf-8').read().splitlines()
records = [json.loads(line.split('P3_QUEUE_EVIDENCE:', 1)[1])
           for line in lines if line.startswith('P3_QUEUE_EVIDENCE:')]
if len(records) != 1 or records[0]['status'] != 'SUCCEEDED' or any(
        not re.fullmatch(r'[0-9a-f]{64}', records[0][key])
        for key in ('input_digest', 'proposal_digest')):
    raise SystemExit('invalid live queue acceptance receipt')
evidence = {**records[0], 'observed_at': now(),
            'release_commit': current()['release']['commit'],
            'database': 'disposable-isolated', 'data_policy': 'SYNTHETIC'}
path = STATE / 'evidence' / f'smoke-p3-queue-{uuid4().hex}.json'
private_json(path, evidence)
print(json.dumps({'status': 'PASS', 'evidence': str(path),
                  'proposal_digest': evidence['proposal_digest']}, sort_keys=True))
PY
printf '%s\n' 'Live synthetic proposal queue, controller restart and immutable result PASS'
