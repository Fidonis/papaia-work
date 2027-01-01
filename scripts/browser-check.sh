#!/usr/bin/env bash
# Runs the browser checks against the workplace (docs/development.md):
# - pk-conform: /_kit/specimen against the kit (styles, tokens, landmarks, reflow) and the
#   frame's zones against the kit's reference images of the module work, light and dark;
# - pk-audit: axe-core over the pages of ui/pages.yaml that need no neighbouring module, light
#   and dark, with the accepted findings of ui/a11y-known.yaml;
# - scripts/browser/csp-check.mjs: the same pages and /_kit/specimen, light and dark, under the
#   Content Security Policy nginx sends in production (the kit's checks bypass it); any
#   violation fails;
# - scripts/browser/notice-check.mjs: with the notice of debug at 1440 × 900, 390 × 844 and
#   320 × 640, that it is in view and the conversation below it stays usable;
# - pk-conform --design: the kit's design rules (contract/design-review.md) over the same pages
#   at 1440 × 900 and 390 × 844 (and reflow at 320 × 640), light and dark. Every finding fails
#   the run. PK_DESIGN_GATE=0 reports only, for a local look at work in progress: findings do
#   not fail the run then, a broken run (usage error, no report) still does.
# pk-audit, the CSP check and the design review run a second time over the pages of the test
# person who holds the administration role, in that person's session.
#
#   scripts/browser-check.sh PORT [REPORT_DIR]
#
# Starts scripts/serve-specimen.py on 127.0.0.1:PORT, stops it on every exit and writes
# pk-conform.json, pk-audit.json, csp.json, pk-design.json (and pk-audit-admin.json,
# csp-admin.json, pk-design-admin.json) and server.log to REPORT_DIR (default .pk/reports). Needs `npm run build` and scripts/browser-tools.sh first.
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
design_gate="${PK_DESIGN_GATE:-1}"
[[ "$design_gate" == 0 || "$design_gate" == 1 ]] || fail "PK_DESIGN_GATE must be 0 or 1"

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
    --env "PK_DESIGN_GATE=${design_gate}" \
    --volume "${root}:${root}:ro" --volume "${root}/.pk:${root}/.pk" \
    --volume "${reports}:${reports}" --volume "${uv}:/usr/local/bin/uv:ro" \
    --workdir "$root" "$image" scripts/browser-check.sh "$port" "$reports"
fi

state=.pk/storage-state.json
pages=.pk/pages.txt
admin_state=.pk/admin-storage-state.json
admin_list=.pk/admin-pages.txt
base="http://127.0.0.1:${port}"
rm -f "$state" "$pages" "$admin_state" "$admin_list" "$reports/pk-conform.json" \
  "$reports/pk-audit.json" "$reports/csp.json" "$reports/pk-design.json" \
  "$reports/pk-audit-admin.json" "$reports/csp-admin.json" "$reports/pk-design-admin.json"

listening() {
  (exec 3<>"/dev/tcp/127.0.0.1/${port}") 2>/dev/null
}

if listening; then
  fail "port ${port} is in use"
fi

# The server in a process group of its own, so that stopping it also stops the Python process
# that uv starts.
setsid uv run --frozen --project src/work-bff python scripts/serve-specimen.py "$port" \
  --storage-state "$state" --pages "$pages" \
  --admin-storage-state "$admin_state" --admin-pages "$admin_list" >"$reports/server.log" 2>&1 &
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
  [[ -s "$state" && -s "$pages" && -s "$admin_state" && -s "$admin_list" ]] && listening && break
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

# The same pages under the policy as served; the script adds /_kit/specimen where it is missing.
csp=0
node scripts/browser/csp-check.mjs --base-url "$base" "${audit_pages[@]}" --themes light,dark \
  --storage-state "$state" --report "$reports/csp.json" || csp=$?

# The notice of debug at three sizes of a window; the pictures are in the reports.
notice=0
node scripts/browser/notice-check.mjs --base-url "$base" --page / \
  --page "$(grep -m 1 -E '^/c/[^/]+$' "$pages")" --storage-state "$state" \
  --pictures "$reports" || notice=$?

design=0
node .pk/package/bin/pk-conform.ts --design --base-url "$base" "${audit_pages[@]}" \
  --known ui/a11y-known.yaml --kit-dir .pk/kit --themes light,dark --storage-state "$state" \
  --report "$reports/pk-design.json" || design=$?

# The pages of the administration, as the test person who holds that role: the frame's
# navigation differs, so they run in that person's session.
admin_pages=()
while IFS= read -r path; do
  admin_pages+=(--page "$path")
done <"$admin_list"
node .pk/package/bin/pk-audit.ts --base-url "$base" "${admin_pages[@]}" \
  --known ui/a11y-known.yaml --kit-dir .pk/kit --themes light,dark \
  --storage-state "$admin_state" --report "$reports/pk-audit-admin.json" || audit=$?
node scripts/browser/csp-check.mjs --base-url "$base" "${admin_pages[@]}" --themes light,dark \
  --storage-state "$admin_state" --report "$reports/csp-admin.json" || csp=$?
admin_design=0
node .pk/package/bin/pk-conform.ts --design --base-url "$base" "${admin_pages[@]}" \
  --known ui/a11y-known.yaml --kit-dir .pk/kit --themes light,dark \
  --storage-state "$admin_state" --report "$reports/pk-design-admin.json" || admin_design=$?
# The graver of the two: a broken run (2) is not hidden by findings (1).
if ((admin_design > design)); then
  design=$admin_design
fi

# Report only: findings (exit 1 with the report written) leave the result alone; a usage error
# or a run that ended without its report does not.
if [[ "$design_gate" == 1 ]]; then
  design_mode=gate
  design_failed=$((design != 0))
else
  design_mode="report only"
  design_failed=0
  if ((design > 1)) || [[ ! -s "$reports/pk-design.json" ]]; then
    design_failed=1
  fi
fi

echo "browser-check: pk-conform exit ${conform}, pk-audit exit ${audit}, csp-check exit ${csp}," \
  "notice-check exit ${notice}," \
  "pk-conform --design exit ${design} (${design_mode}); reports in ${reports}"
((conform == 0 && audit == 0 && csp == 0 && notice == 0 && design_failed == 0))
