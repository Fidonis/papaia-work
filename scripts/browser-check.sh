#!/usr/bin/env bash
# Runs the kit's browser checks against the workplace (docs/development.md):
# - pk-conform: /_kit/specimen against the kit (styles, tokens, landmarks, reflow) and the
#   frame's zones against the kit's reference images of the module work, light and dark;
# - pk-audit: axe-core over the pages of ui/pages.yaml that need no neighbouring module, light
#   and dark, with the accepted findings of ui/a11y-known.yaml.
#
#   scripts/browser-check.sh PORT [REPORT_DIR]
#
# Starts scripts/serve-specimen.py on 127.0.0.1:PORT, stops it on every exit and writes
# pk-conform.json, pk-audit.json and server.log to REPORT_DIR (default .pk/reports).
# Needs `npm run build` and scripts/browser-tools.sh first.
#
# The checks run with the Chromium of the Playwright image below. In CI the job runs in that
# image. Locally, PK_CONTAINER=1 runs this script in it with Docker: server and checks share
# the container's own network, so PORT is a port inside the container and nothing listens on
# the host. The repository is mounted read-only, except .pk/; the container installs work-bff's
# locked environment in its /tmp with the host's uv and the image's Python 3.12.
set -euo pipefail

image="mcr.microsoft.com/playwright:v1.65.1-noble@sha256:1507cbfc550a63a6b7396791ca4f00df17beb56342d2447b3f106c306f525579"

usage() {
  echo "usage: scripts/browser-check.sh PORT [REPORT_DIR]" >&2
  exit 2
}

fail() {
  echo "browser-check: $*" >&2
  exit 2
}

[[ $# -ge 1 && $# -le 2 ]] || usage
port="$1"
if [[ ! "$port" =~ ^[0-9]{4,5}$ ]] || ((port < 1024 || port > 65535)); then
  usage
fi

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$root"

for need in .pk/package/bin/pk-conform.ts .pk/node_modules/playwright-core .pk/kit/contract; do
  [[ -e "$need" ]] || fail "missing ${need}; run scripts/browser-tools.sh first"
done
[[ -f src/work-web/dist/.vite/manifest.json ]] || fail "no front end build; run npm run build first"

reports="${2:-.pk/reports}"
mkdir -p "$reports"
reports="$(cd "$reports" && pwd)"

if [[ "${PK_CONTAINER:-0}" == 1 ]]; then
  command -v uv >/dev/null || fail "uv is not installed"
  uv="$(readlink -f "$(command -v uv)")"
  exec docker run --rm --init --shm-size=1g --user "$(id -u):$(id -g)" \
    --env HOME=/tmp --env UV_CACHE_DIR=/tmp/uv-cache --env UV_PROJECT_ENVIRONMENT=/tmp/venv \
    --env UV_PYTHON=python3.12 --env UV_PYTHON_DOWNLOADS=never \
    --volume "${root}:${root}:ro" --volume "${root}/.pk:${root}/.pk" \
    --volume "${reports}:${reports}" --volume "${uv}:/usr/local/bin/uv:ro" \
    --workdir "$root" "$image" scripts/browser-check.sh "$port" "$reports"
fi

state=.pk/storage-state.json
pages=.pk/pages.txt
base="http://127.0.0.1:${port}"
rm -f "$state" "$pages" "$reports/pk-conform.json" "$reports/pk-audit.json"

listening() {
  (exec 3<>"/dev/tcp/127.0.0.1/${port}") 2>/dev/null
}

if listening; then
  fail "port ${port} is in use"
fi

# The server in a process group of its own, so that stopping it also stops the Python process
# that uv starts.
setsid uv run --frozen --project src/work-bff python scripts/serve-specimen.py "$port" \
  --storage-state "$state" --pages "$pages" >"$reports/server.log" 2>&1 &
server=$!

stop() {
  kill -TERM -- "-${server}" 2>/dev/null || true
  wait "$server" 2>/dev/null || true
}
trap stop EXIT

for _ in $(seq 1 120); do
  if ! kill -0 "$server" 2>/dev/null; then
    cat "$reports/server.log" >&2
    fail "the server has stopped"
  fi
  [[ -s "$state" && -s "$pages" ]] && listening && break
  sleep 0.5
done
listening || fail "the server is not ready on ${base}"

conform=0
node .pk/package/bin/pk-conform.ts --base-url "$base" --module work --images compare \
  --kit-dir .pk/kit --themes light,dark --storage-state "$state" \
  --report "$reports/pk-conform.json" || conform=$?

audit_pages=()
while IFS= read -r path; do
  audit_pages+=(--page "$path")
done <"$pages"
audit=0
node .pk/package/bin/pk-audit.ts --base-url "$base" "${audit_pages[@]}" \
  --known ui/a11y-known.yaml --kit-dir .pk/kit --themes light,dark --storage-state "$state" \
  --report "$reports/pk-audit.json" || audit=$?

echo "browser-check: pk-conform exit ${conform}, pk-audit exit ${audit}; reports in ${reports}"
((conform == 0 && audit == 0))
