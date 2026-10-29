#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
api_image=${1:?fixed API image required}
db_image=${2:?fixed DB image required}
drill="etl-ai-trial-parser-drill-${CI_JOB_ID:-local-$$}"
cleanup() {
    result=$?
    if [ "$result" -eq 0 ]; then
        docker rm -f "$drill-worker" "$drill-db" >/dev/null 2>&1 || true
        docker network rm "$drill" >/dev/null 2>&1 || true
        docker volume rm "$drill-db" "$drill-artifacts" "$drill-scratch" >/dev/null 2>&1 || true
        docker image rm "$drill-helper" >/dev/null 2>&1 || true
    else
        docker stop "$drill-worker" "$drill-db" >/dev/null 2>&1 || true
        printf 'FAILED: retained isolated drill resources %s\n' "$drill"
    fi
}
trap cleanup EXIT
# Stream build context: CI /builds paths are not host bind-mount paths.
docker build --pull=false -t "$drill-helper" -f - . <<EOF
FROM $api_image
COPY scripts /drills
ENV PYTHONPATH=/app
EOF
docker network create --internal "$drill" >/dev/null
for suffix in db artifacts scratch; do docker volume create "$drill-$suffix" >/dev/null; done
docker run --rm --network none --user 0:0 -v "$drill-artifacts:/artifacts" -v "$drill-scratch:/scratch" \
    "$api_image" sh -c 'chown 10001:10001 /artifacts /scratch && chmod 0700 /artifacts /scratch'
docker run -d --name "$drill-db" --network "$drill" --network-alias db --memory 768m \
    -v "$drill-db:/var/lib/postgresql/data" -e POSTGRES_HOST_AUTH_METHOD=trust -e POSTGRES_DB=parser_drill "$db_image" >/dev/null
wait_db() {
    i=0
    until docker exec "$drill-db" pg_isready -U postgres -d parser_drill >/dev/null; do
        i=$((i+1)); test "$i" -lt 30; sleep 1
    done
}
fixture() {
    docker run --rm -i --network "$drill" --memory 768m --user 10001:10001 \
        -v "$drill-artifacts:/var/lib/etl-ai/artifacts" \
        -e ETL_AI_DATABASE_URL=postgresql://postgres@db/parser_drill -e PYTHONPATH=/app \
        "$drill-helper" python /drills/parser_drill_fixture.py "$@"
}
wait_status() {
    wanted=$1; limit=$2; i=0
    while [ "$(fixture status)" != "$wanted" ]; do
        i=$((i+1)); test "$i" -lt "$limit"; sleep 1
    done
}
wait_db
fixture seed
docker run -d --name "$drill-worker" --network "$drill" --memory 2g --cpus 1 --pids-limit 32 \
    --user 10001:10001 --cap-drop ALL --security-opt no-new-privileges:true --read-only \
    --label com.docker.compose.project=etl-ai-trial --label com.docker.compose.service=parser \
    --label "etl-ai.drill=$drill" \
    --tmpfs /tmp:rw,nosuid,nodev,size=32m \
    -v "$drill-artifacts:/var/lib/etl-ai/artifacts:ro" -v "$drill-scratch:/var/lib/etl-ai/parser-scratch" \
    -e ETL_AI_DATABASE_URL=postgresql://postgres@db/parser_drill \
    "$api_image" python -m app.parse_worker >/dev/null
test "$(fixture status)" = QUEUED
docker inspect "$drill-worker" | fixture verify-runtime
docker restart "$drill-db" >/dev/null
wait_db
docker restart "$drill-worker" >/dev/null
fixture resume
wait_status VALID 30
fixture verify-valid
docker restart "$drill-worker" >/dev/null
fixture verify-valid
fixture seed large
fixture resume
wait_status PARSING 15
docker kill "$drill-worker" >/dev/null
docker restart "$drill-db" >/dev/null
wait_db
docker start "$drill-worker" >/dev/null
# Wait for the real 60-second heartbeat expiry; do not fake database timestamps.
wait_status UNKNOWN 75
docker stop "$drill-worker" >/dev/null
docker inspect "$drill-worker" | fixture reconcile
printf '%s\n' 'Parser runtime restart/loss/fencing/reconciliation PASS'
