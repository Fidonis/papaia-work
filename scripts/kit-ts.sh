#!/usr/bin/env bash
# Type-checks the TypeScript sources of the vendored @papaia/kit with the front end's
# compiler and settings (docs/kit-integration.md, risk R2). The npm package is unpacked
# into .pk/ (ignored by git), outside node_modules. Needs `npm ci` at the repository root.
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$root"

version="$(sed -n 's/^version = "\(.*\)"$/\1/p' kit.lock)"
if [[ -z "$version" ]]; then
  echo "kit-ts: no version in kit.lock" >&2
  exit 2
fi

rm -rf .pk/package
mkdir -p .pk
tar -xzf "vendor/papaia-kit/${version}/papaia-kit-${version}.tgz" -C .pk package/package.json package/src
npm exec --workspace src/work-web -- tsc --noEmit -p tsconfig.kit.json
echo "kit-ts: @papaia/kit ${version} passes the front end's compiler"
