#!/usr/bin/env bash
# Prepares the kit's browser checks pk-conform and pk-audit (scripts/browser-check.sh,
# docs/development.md) in .pk/ (ignored by git):
# - .pk/package: the kit's npm package named in kit.lock, checked against its sha256. It stays
#   outside node_modules, where Node strips the types of the package's .ts sources.
# - .pk/node_modules: playwright-core and axe-core in the versions the kit pins
#   (contract/specimen.yaml), from scripts/browser/package-lock.json. Chromium comes with the
#   Playwright image the checks run in.
# - .pk/kit, the folder for --kit-dir: the installed wheel's _data and the kit's reference
#   images (refimg/) from the archive kit.lock lists.
#
# PK_REFIMG_ARCHIVE names another reference image archive for a local run, for example of a kit
# build that is not released yet; PK_REFIMG_SHA256 is then its sha256, if known. CI sets neither.
# Needs `uv sync` in src/work-bff and npm.
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$root"

fail() {
  echo "browser-tools: $*" >&2
  exit 2
}

# kit.lock and the installed wheel, one value per line: version, npm package path and sha256,
# reference image archive path and sha256 (empty when kit.lock lists none), the installed
# papaia-kit version and the wheel's _data folder.
mapfile -t kit < <(
  uv run --frozen --project src/work-bff python - <<'PYTHON'
import tomllib
from importlib import metadata
from importlib.resources import files
from pathlib import Path

lock = tomllib.loads(Path("kit.lock").read_text(encoding="utf-8"))
version = lock["version"]


def entry(name: str) -> tuple[str, str]:
    found = [f for f in lock["files"] if Path(f["path"]).name == name]
    return (found[0]["path"], found[0]["sha256"]) if found else ("", "")


package = entry(f"papaia-kit-{version}.tgz")
refimg = entry(f"papaia-kit-refimg-{version}.tar.gz")
print(version, *package, *refimg, metadata.version("papaia-kit"), sep="\n")
print(files("papaia_kit") / "_data")
PYTHON
)
[[ ${#kit[@]} -eq 7 ]] || fail "cannot read kit.lock or the installed papaia-kit"
version="${kit[0]}"
package="${kit[1]}"
package_sha="${kit[2]}"
refimg="${kit[3]}"
refimg_sha="${kit[4]}"
installed="${kit[5]}"
data="${kit[6]}"

[[ -n "$package" ]] || fail "kit.lock lists no papaia-kit-${version}.tgz"
[[ "$installed" == "$version" ]] ||
  fail "papaia-kit ${installed} is installed, kit.lock pins ${version}; run uv sync in src/work-bff"
[[ -d "$data/contract" ]] || fail "no contract/ in ${data}"

check_sha256() {
  local file="$1" expected="$2"
  [[ -f "$file" ]] || fail "missing ${file}"
  if ! echo "${expected}  ${file}" | sha256sum --check --strict --quiet -; then
    fail "${file} does not have the sha256 ${expected}"
  fi
}

# The npm package with pk-conform and pk-audit.
check_sha256 "$package" "$package_sha"
rm -rf .pk/package .pk/kit
mkdir -p .pk
tar -xzf "$package" -C .pk --no-same-owner package
echo "browser-tools: @papaia/kit ${version} in .pk/package"

# playwright-core and axe-core in the pinned versions; no install scripts run.
cp scripts/browser/package.json scripts/browser/package-lock.json .pk/
npm ci --prefix .pk --ignore-scripts --no-audit --no-fund --loglevel=error

# The folder for --kit-dir.
archive="${PK_REFIMG_ARCHIVE:-}"
if [[ -n "$archive" ]]; then
  if [[ -n "${PK_REFIMG_SHA256:-}" ]]; then
    check_sha256 "$archive" "$PK_REFIMG_SHA256"
  else
    [[ -f "$archive" ]] || fail "missing ${archive}"
    echo "browser-tools: reference images from ${archive}, not from kit.lock;" \
      "sha256 $(sha256sum "$archive" | cut -d ' ' -f 1)"
  fi
elif [[ -n "$refimg" ]]; then
  archive="$refimg"
  check_sha256 "$archive" "$refimg_sha"
else
  fail "kit.lock lists no papaia-kit-refimg-${version}.tar.gz; for a local run set PK_REFIMG_ARCHIVE"
fi
outside="$(tar -tzf "$archive" | grep -v '^refimg/' || true)"
[[ -z "$outside" ]] || fail "${archive} holds files outside refimg/"
mkdir -p .pk/kit
cp -R "$data/." .pk/kit/
tar -xzf "$archive" -C .pk/kit --no-same-owner refimg
echo "browser-tools: --kit-dir .pk/kit with contract/ of papaia-kit ${installed}" \
  "and $(find .pk/kit/refimg -name '*.png' | wc -l) reference images"
