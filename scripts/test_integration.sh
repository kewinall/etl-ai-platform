#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
run_id="etl-ai-ci-${CI_JOB_ID:-local-$$}"
pg="$run_id-db-image"
cleanup() {
    docker rm -f "$run_id-test" "$run_id-db" >/dev/null 2>&1 || true
    docker network rm "$run_id" >/dev/null 2>&1 || true
    rm -f "/tmp/$run_id.dump"
}
trap cleanup EXIT INT TERM
# Build before entering an isolated, no-egress test network.
docker build -f backend/Dockerfile.test -t "$run_id-test" backend
docker build -t "$pg" database
# Synthetic, ephemeral test DB only; no published ports or persisted credentials.
docker network create --internal "$run_id" >/dev/null
docker run -d --name "$run_id-db" --network "$run_id" --network-alias db \
    --memory 768m --tmpfs /var/lib/postgresql/data:rw,size=512m \
    -e POSTGRES_HOST_AUTH_METHOD=trust -e POSTGRES_DB=etl_ai_test "$pg" >/dev/null
i=0
until docker exec "$run_id-db" pg_isready -U postgres -d etl_ai_test >/dev/null; do
    i=$((i+1)); test "$i" -lt 30; sleep 1
done
docker run --rm --name "$run_id-test" --network "$run_id" --memory 768m \
    -e ETL_AI_DATABASE_URL=postgresql://postgres@db/etl_ai_test \
    -e ETL_AI_ARTIFACT_ROOT=/tmp/artifacts "$run_id-test" pytest -q tests/test_auth.py tests/test_data.py tests/test_events.py tests/test_queue.py tests/test_reviews.py tests/test_todos.py tests/test_ops_contract.py tests/test_health.py tests/test_source_contracts.py tests/test_source_reviews.py
# Restore into a new DB, verify schema/content fingerprints and idempotent migration.
docker exec "$run_id-db" pg_dump -U postgres -Fc etl_ai_test > "/tmp/$run_id.dump"
docker exec "$run_id-db" createdb -U postgres etl_ai_restored
docker exec -i "$run_id-db" pg_restore -U postgres -d etl_ai_restored < "/tmp/$run_id.dump"
docker run --rm --network "$run_id" -e ETL_AI_DATABASE_URL=postgresql://postgres@db/etl_ai_restored \
    "$run_id-test" python -m app.migrate
before=$(docker exec "$run_id-db" psql -U postgres -d etl_ai_test -Atc "SELECT md5(string_agg(row_to_json(r)::text,'' ORDER BY id)) FROM revisions r")
after=$(docker exec "$run_id-db" psql -U postgres -d etl_ai_restored -Atc "SELECT md5(string_agg(row_to_json(r)::text,'' ORDER BY id)) FROM revisions r")
test -n "$before"
test "$before" = "$after"
before=$(docker exec "$run_id-db" psql -U postgres -d etl_ai_test -Atc "SELECT md5(string_agg(row_to_json(r)::text,'' ORDER BY id)) FROM source_revisions r")
after=$(docker exec "$run_id-db" psql -U postgres -d etl_ai_restored -Atc "SELECT md5(string_agg(row_to_json(r)::text,'' ORDER BY id)) FROM source_revisions r")
test -n "$before"
test "$before" = "$after"
printf '%s\n' 'PostgreSQL integration and independent database restore PASS'
