#!/bin/sh
# Local browser acceptance against isolated, disposable PostgreSQL + real API.
set -eu
cd "$(dirname "$0")/.."
run_id="etl-ai-ci-browser-$$"
state="$(pwd)/.state/browser-$run_id"
mkdir -p "$state"
chmod 700 "$state"
port=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1]); s.close()')
origin="http://127.0.0.1:$port"
cleanup() {
    docker rm -f "$run_id-web" "$run_id-parser" "$run_id-api" "$run_id-db" >/dev/null 2>&1 || true
    docker network rm "$run_id" >/dev/null 2>&1 || true
    docker network rm "$run_id-edge" >/dev/null 2>&1 || true
    docker volume rm "$run_id-artifacts" "$run_id-scratch" >/dev/null 2>&1 || true
    rm -f "$state/activation.txt"
}
trap cleanup EXIT INT TERM
docker build -t "$run_id-api" backend > "$state/api-build.log" 2>&1
docker build -t "$run_id-web" frontend > "$state/web-build.log" 2>&1
docker build -t "$run_id-db" database > "$state/db-build.log" 2>&1
docker volume create "$run_id-artifacts" >/dev/null
docker volume create "$run_id-scratch" >/dev/null
docker run --rm --network none --user 0:0 -v "$run_id-artifacts:/artifacts" -v "$run_id-scratch:/scratch" "$run_id-api" sh -c 'chown 10001:10001 /artifacts /scratch && chmod 0700 /artifacts /scratch'
docker network create --internal "$run_id" >/dev/null
docker network create "$run_id-edge" >/dev/null
docker run -d --name "$run_id-db" --network "$run_id" --network-alias db --memory 768m \
    --tmpfs /var/lib/postgresql/data:rw,size=512m -e POSTGRES_HOST_AUTH_METHOD=trust -e POSTGRES_DB=etl_ai_test "$run_id-db" >/dev/null
i=0
until docker exec "$run_id-db" pg_isready -U postgres -d etl_ai_test >/dev/null; do i=$((i+1)); if test "$i" -ge 30; then docker logs "$run_id-db"; exit 1; fi; sleep 1; done
docker run -d --name "$run_id-api" --network "$run_id" --network-alias api --memory 384m \
    -v "$run_id-artifacts:/tmp/artifacts" -e ETL_AI_DATABASE_URL=postgresql://postgres@db/etl_ai_test -e ETL_AI_MODE=trial_http \
    -e ETL_AI_ORIGIN="$origin" -e ETL_AI_IDENTITY_KEY_FILE=/tmp/identity_key -e ETL_AI_ARTIFACT_ROOT=/tmp/artifacts \
    "$run_id-api" sh -c 'python -m app.migrate && python -c "import os; from pathlib import Path; p=Path(\"/tmp/identity_key\"); p.exists() or p.write_bytes(os.urandom(32))" && uvicorn app.main:app --host 0.0.0.0 --port 8000' >/dev/null
i=0
until docker exec "$run_id-api" python -c 'import urllib.request; urllib.request.urlopen("http://127.0.0.1:8000/api/health/live")' >/dev/null 2>&1; do i=$((i+1)); if test "$i" -ge 30; then docker logs "$run_id-api"; docker logs "$run_id-db"; exit 1; fi; sleep 1; done
docker exec -d "$run_id-api" python -m app.events
docker run -d --name "$run_id-parser" --network "$run_id" --memory 2g --cpus 1 --pids-limit 32 --read-only --cap-drop ALL --security-opt no-new-privileges:true \
    -v "$run_id-artifacts:/var/lib/etl-ai/artifacts:ro" -v "$run_id-scratch:/var/lib/etl-ai/parser-scratch" \
    -e ETL_AI_DATABASE_URL=postgresql://postgres@db/etl_ai_test "$run_id-api" python -m app.parse_worker >/dev/null
docker exec "$run_id-api" python -m app.bootstrap --output /tmp/activation.txt >/dev/null
docker cp "$run_id-api:/tmp/activation.txt" "$state/activation.txt" >/dev/null
chmod 600 "$state/activation.txt"
# The test gateway publishes only loopback. Actual LAN allowlist is tested at
# deployment, never inferred from this isolated browser gateway.
cat > "$state/nginx.conf" <<'NGINX'
server {
    listen 8080;
    root /usr/share/nginx/html;
    location /api/ { proxy_pass http://api:8000; proxy_set_header Host $host; proxy_set_header X-Forwarded-Proto $scheme; }
    location / { try_files $uri $uri/ /index.html; }
}
NGINX
docker run -d --name "$run_id-web" --network "$run_id" --network "$run_id-edge" --memory 128m \
    -p "127.0.0.1:$port:8080" -v "$state/nginx.conf:/etc/nginx/conf.d/default.conf:ro,z" "$run_id-web" >/dev/null
i=0
until python3 -c 'import sys,urllib.request; urllib.request.urlopen(sys.argv[1]+"/api/health/live")' "$origin" >/dev/null 2>&1; do
    i=$((i+1)); if test "$i" -ge 30; then docker logs "$run_id-web"; exit 1; fi; sleep 1
done
export ETL_AI_BROWSER_STATE="$state" ETL_AI_BROWSER_ORIGIN="$origin"
export ETL_AI_BROWSER_API_CONTAINER="$run_id-api" ETL_AI_BROWSER_PARSER_CONTAINER="$run_id-parser"
export NODE_PATH="${ETL_AI_NODE_MODULES:-/home/homeadmin/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules}"
case "${ETL_AI_BROWSER_SCENARIO:-core}" in
    capacity) node scripts/browser_capacity.cjs ;;
    p3) node scripts/browser_p3.cjs ;;
    p4-connections) node scripts/browser_p4_connections.cjs ;;
    p4-run-ops) node scripts/browser_p4_run_ops.cjs ;;
    core) python3 scripts/browser_fixtures.py "$state"; node scripts/browser_acceptance.cjs ;;
    *) echo 'unknown browser acceptance scenario' >&2; exit 2 ;;
esac
printf 'Browser evidence: %s\n' "$state"
