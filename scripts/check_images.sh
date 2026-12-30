#!/bin/sh
set -eu
scanner='aiserver/ci-tools@sha256:686b7325b297201217db77f21840317fe21e83f583844e6b2aaedffb2c8eeaff'
if [ "${GITHUB_ACTIONS:-}" = true ]; then
    scanner=aquasec/trivy@sha256:6c905f47039ccead7e05e9c452b9a880e02d5a410d7eb6b70fa71fd9f7f54a36
fi
failed=0
for image in "$@"; do
    printf 'Scanning %s\n' "$image"
    docker image save "$image" | docker run --rm -i --memory 1536m \
        -v etl-ai-trial-trivy-cache:/root/.cache/trivy --entrypoint sh "$scanner" -c \
        'cat > /tmp/image.tar && trivy image --input /tmp/image.tar --scanners vuln --severity HIGH,CRITICAL --exit-code 1 --no-progress' || failed=1
done
exit "$failed"
