#!/usr/bin/env bash
# Scans built images for known vulnerabilities and secrets with the pinned Trivy image:
# HIGH and CRITICAL findings that have a fix fail the scan, and so does every secret outside the
# one exception in security/trivy-secret.yaml.
#
#   scripts/image-scan.sh IMAGE [IMAGE ...]
set -euo pipefail

TRIVY_IMAGE="docker.io/aquasec/trivy:0.76.2@sha256:8f6bb947dbc528902e11f2f5be52f7b519f6a39d5d148f41166f2040499768fb"

if [[ $# -lt 1 ]]; then
  echo "usage: scripts/image-scan.sh IMAGE [IMAGE ...]" >&2
  exit 2
fi

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
status=0
for image in "$@"; do
  echo "image-scan: ${image}"
  docker run --rm \
    -v /var/run/docker.sock:/var/run/docker.sock \
    -v "${root}/security/trivy-secret.yaml:/config/trivy-secret.yaml:ro" \
    "${TRIVY_IMAGE}" image \
    --scanners vuln,secret \
    --secret-config /config/trivy-secret.yaml \
    --severity HIGH,CRITICAL \
    --ignore-unfixed \
    --exit-code 1 \
    --no-progress \
    "${image}" || status=1
done
exit "${status}"
