#!/bin/sh
set -eu
scanner='aiserver/ci-tools@sha256:686b7325b297201217db77f21840317fe21e83f583844e6b2aaedffb2c8eeaff'
for image in "$@"; do
    printf 'Scanning %s\n' "$image"
    docker image save "$image" | docker run --rm -i --memory 1536m \
        -v etl-ai-trial-trivy-cache:/root/.cache/trivy "$scanner" sh -c \
        'cat > /tmp/image.tar && trivy image --input /tmp/image.tar --scanners vuln --severity HIGH,CRITICAL --exit-code 1 --no-progress'
done
