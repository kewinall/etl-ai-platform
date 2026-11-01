#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
run_id="etl-ai-ci-${CI_JOB_ID:-local-$$}"
pg="$run_id-db-image"
archive_check="$run_id-archive-check"
gate_test="$run_id-gate-test"
cleanup() {
    docker rm -f "$run_id-test" "$run_id-db" >/dev/null 2>&1 || true
    docker network rm "$run_id" >/dev/null 2>&1 || true
    docker volume rm "$run_id-blobs" "$run_id-restored-blobs" "$run_id-dbdata" >/dev/null 2>&1 || true
    docker image rm "$archive_check" >/dev/null 2>&1 || true
    docker image rm "$gate_test" >/dev/null 2>&1 || true
    rm -f "/tmp/$run_id.dump" "/tmp/$run_id.artifacts.tar"
}
trap cleanup EXIT INT TERM
# Build before entering an isolated, no-egress test network.
docker build -f backend/Dockerfile.test -t "$run_id-test" backend
docker build -t "$pg" database
# Include only the host-side gate and bundle validation modules needed by the
# PostgreSQL lifecycle integration case; never send .secrets or .state.
docker build --pull=false -t "$gate_test" -f - scripts <<EOF
FROM $run_id-test
COPY p4_credentials.py p4_execution_gate.py p4_bound_bundle.py p4_runtime_secrets.py /work/scripts/
EOF
# CI's Docker CLI image has no Python and its checkout path is not a host bind
# path. Stream the two operator modules into an isolated helper image instead.
docker build --pull=false -t "$archive_check" -f - scripts <<EOF
FROM $run_id-test
COPY trial_ops.py trial_recovery.py /checks/
EOF
docker volume create "$run_id-blobs" >/dev/null
docker volume create "$run_id-restored-blobs" >/dev/null
docker volume create "$run_id-dbdata" >/dev/null
docker run --rm --network none -v "$run_id-blobs:/original" -v "$run_id-restored-blobs:/restored" \
    "$run_id-test" sh -c 'chown 10001:10001 /original /restored && chmod 0700 /original /restored'
# Synthetic, ephemeral test DB only; no published ports or persisted credentials.
docker network create --internal "$run_id" >/dev/null
docker run -d --name "$run_id-db" --network "$run_id" --network-alias db \
    --memory 768m -v "$run_id-dbdata:/var/lib/postgresql/data" \
    -e POSTGRES_HOST_AUTH_METHOD=trust -e POSTGRES_DB=etl_ai_test "$pg" >/dev/null
i=0
until docker exec "$run_id-db" pg_isready -U postgres -d etl_ai_test >/dev/null; do
    i=$((i+1)); test "$i" -lt 30; sleep 1
done
docker run --rm --name "$run_id-test" --network "$run_id" --memory 768m --user 10001:10001 \
    -v "$run_id-blobs:/tmp/artifacts" \
    -e ETL_AI_DATABASE_URL=postgresql://postgres@db/etl_ai_test \
    -e ETL_AI_ARTIFACT_ROOT=/tmp/artifacts "$gate_test" pytest -q tests/test_auth.py tests/test_data.py tests/test_events.py tests/test_queue.py tests/test_ai_queue.py tests/test_ai_proposal_api.py tests/test_reviews.py tests/test_requirements_questions.py tests/test_todos.py tests/test_ops_contract.py tests/test_health.py tests/test_source_contracts.py tests/test_source_reviews.py tests/test_uploads.py tests/test_parser_dispatch.py tests/test_source_intakes.py tests/test_active_sources.py tests/test_design_versions.py tests/test_testsets.py tests/test_evaluation_receipts.py tests/test_design_reviews.py tests/test_p3_candidates.py tests/test_p4_connections.py tests/test_p4_activation.py tests/test_execution_reviews.py tests/test_execution_runs.py tests/test_p4_runtime_run_setup.py tests/test_p4_p0_customer_api_run.py tests/test_p4_p0_decimal_api_run.py tests/test_p4_p0_zero_api_run.py tests/test_p4_queue_binding.py tests/test_p4_run_ops.py tests/test_p4_write_intent.py tests/test_p4_staging_attempt.py tests/test_p4_staging_verification.py tests/test_p4_publication_contract.py tests/test_p4_publication_attempt.py tests/test_p4_customer_publication_attempt.py tests/test_p4_decimal_publication_attempt.py tests/test_p4_final_verification.py tests/test_p4_reconciliation_request.py tests/test_p4_reconciliation_observation.py
# Retain real receipts and two selection versions in a dedicated recovery schema.
recovery_before=$(docker run --rm --network "$run_id" --memory 768m --user 10001:10001 \
    -v "$run_id-blobs:/tmp/artifacts" -e ETL_AI_DATABASE_URL=postgresql://postgres@db/etl_ai_test \
    -e ETL_AI_ARTIFACT_ROOT=/tmp/artifacts "$run_id-test" python tests/parser_recovery_fixture.py seed)
p4_recovery_before=$(docker run --rm --network "$run_id" --memory 768m --user 10001:10001 \
    -v "$run_id-blobs:/tmp/artifacts" -e ETL_AI_DATABASE_URL=postgresql://postgres@db/etl_ai_test \
    -e ETL_AI_ARTIFACT_ROOT=/tmp/artifacts "$gate_test" python tests/p4_run_recovery_fixture.py seed)
# Verify the same nonempty source/intake artifact hierarchy with the operator's
# actual backup archive contract before copying to an independent volume.
docker run --rm --network none --user 10001:10001 -v "$run_id-blobs:/artifacts:ro" \
    "$run_id-test" tar cf - -C /artifacts . > "/tmp/$run_id.artifacts.tar"
docker run --rm --network none -i "$archive_check" python -c 'import shutil,sys,tempfile; sys.path.insert(0,"/checks"); from trial_recovery import validate_artifact_tar; f=tempfile.NamedTemporaryFile(); shutil.copyfileobj(sys.stdin.buffer,f); f.flush(); validate_artifact_tar(f.name)' < "/tmp/$run_id.artifacts.tar"
printf '%s\n' 'Nonempty source and intake backup archive paths PASS'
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
docker run --rm --network none --user 10001:10001 -v "$run_id-blobs:/original:ro" -v "$run_id-restored-blobs:/restored" \
    "$run_id-test" sh -c 'cd /original && tar cf - . | tar xf - -C /restored'
before=$(docker run --rm --network "$run_id" --user 10001:10001 -v "$run_id-blobs:/tmp/artifacts:ro" \
    -e ETL_AI_DATABASE_URL=postgresql://postgres@db/etl_ai_test -e ETL_AI_ARTIFACT_ROOT=/tmp/artifacts \
    "$run_id-test" python -c 'import json; from app.db import connect; from app.uploads import storage_manifest; c=connect(); print(json.dumps(storage_manifest(c),sort_keys=True))')
after=$(docker run --rm --network "$run_id" --user 10001:10001 -v "$run_id-restored-blobs:/tmp/artifacts:ro" \
    -e ETL_AI_DATABASE_URL=postgresql://postgres@db/etl_ai_restored -e ETL_AI_ARTIFACT_ROOT=/tmp/artifacts \
    "$run_id-test" python -c 'import json; from app.db import connect; from app.uploads import storage_manifest; c=connect(); print(json.dumps(storage_manifest(c),sort_keys=True))')
test "$before" != '[]'
test "$before" = "$after"
printf '%s\n' 'Original source bytes and chunks restored to independent volume PASS'
before=$(docker exec "$run_id-db" psql -U postgres -d etl_ai_test -Atc "SELECT md5(string_agg(row_to_json(r)::text,'' ORDER BY id)) FROM source_revisions r")
after=$(docker exec "$run_id-db" psql -U postgres -d etl_ai_restored -Atc "SELECT md5(string_agg(row_to_json(r)::text,'' ORDER BY id)) FROM source_revisions r")
test -n "$before"
test "$before" = "$after"
printf '%s\n' 'PostgreSQL integration and independent database restore PASS'

recovery_after=$(docker run --rm --network "$run_id" --memory 768m --user 10001:10001 \
    -v "$run_id-restored-blobs:/tmp/artifacts:ro" -e ETL_AI_DATABASE_URL=postgresql://postgres@db/etl_ai_restored \
    -e ETL_AI_ARTIFACT_ROOT=/tmp/artifacts "$run_id-test" python tests/parser_recovery_fixture.py verify)
test -n "$recovery_before"
test "$recovery_before" = "$recovery_after"
printf '%s\n' 'Nonempty parser receipts, selection history, dataset and original bytes independently restored PASS'
p4_recovery_after=$(docker run --rm --network "$run_id" --memory 768m --user 10001:10001 \
    -v "$run_id-restored-blobs:/tmp/artifacts:ro" -e ETL_AI_DATABASE_URL=postgresql://postgres@db/etl_ai_restored \
    -e ETL_AI_ARTIFACT_ROOT=/tmp/artifacts "$gate_test" python tests/p4_run_recovery_fixture.py verify)
test -n "$p4_recovery_before"
test "$p4_recovery_before" = "$p4_recovery_after"
printf '%s\n' 'Nonempty P4 Run, grant, task, intent, publication scope, staging/final verification and publication attempt independently restored PASS'
