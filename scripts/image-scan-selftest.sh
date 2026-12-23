#!/usr/bin/env bash
# Shows that scripts/image-scan.sh fails where it has to, with two images made on the spot:
# an image without findings passes, an image with a HIGH finding that has a fix fails, and the
# scan fails when the vulnerability database cannot be loaded. The images hold the metadata of
# one Python package each and nothing else; `docker import` makes them without a base image and
# they are removed at the end. A failed scan counts only when its output names the reason.
#
#   scripts/image-scan-selftest.sh
set -euo pipefail

# urllib3 before 1.24.2: HIGH, with a fix.
FINDING_PACKAGE="urllib3"
FINDING_VERSION="1.24.1"
FINDING="CVE-2019-11324"
# Trivy's message when the download of the database fails.
DB_ERROR="failed to download vulnerability DB"

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
name="papaia-work-scan-selftest-$$-${RANDOM}"
work="$(mktemp -d)"

cleanup() {
  docker image rm --force "${name}:clean" "${name}:finding" > /dev/null 2>&1 || true
  rm -rf "${work}"
}
trap cleanup EXIT

die() {
  echo "image-scan-selftest: $*" >&2
  exit 1
}

# seed TAG PACKAGE VERSION: the image ${name}:TAG with one installed Python package.
seed() {
  local tag="$1" package="$2" version="$3" dir
  dir="${work}/${tag}/usr/lib/python3.12/site-packages/${package}-${version}.dist-info"
  mkdir -p "${dir}"
  printf 'Metadata-Version: 2.1\nName: %s\nVersion: %s\n' "${package}" "${version}" \
    > "${dir}/METADATA"
  tar -C "${work}/${tag}" -cf - . | docker import - "${name}:${tag}" > /dev/null
}

# scan TAG: scans ${name}:TAG and keeps the exit status and the output.
scan() {
  status=0
  output="$("${root}/scripts/image-scan.sh" "${name}:$1" 2>&1)" || status=$?
  printf '%s\n' "${output}"
}

seed clean papaia-work-scan-selftest 1.0.0
seed finding "${FINDING_PACKAGE}" "${FINDING_VERSION}"

echo "image-scan-selftest: an image without findings passes"
scan clean
[[ "${status}" == 0 ]] || die "the scan fails an image without findings"

echo "image-scan-selftest: an image with ${FINDING} fails"
scan finding
[[ "${status}" != 0 ]] || die "the scan passes an image with ${FINDING}"
[[ "${output}" == *"${FINDING}"* ]] || die "the scan fails without naming ${FINDING}"

# The same scan with a docker that runs every container without a network: the scanner still
# reads the image through the Docker socket, but cannot download the database. The image is the
# clean one, so only the database can make the scan fail.
echo "image-scan-selftest: without the vulnerability database the scan fails"
mkdir "${work}/bin"
docker_path="$(command -v docker)"
cat > "${work}/bin/docker" << SHIM
#!/bin/sh
if [ "\$1" = run ]; then
  shift
  exec "${docker_path}" run --network none "\$@"
fi
exec "${docker_path}" "\$@"
SHIM
chmod +x "${work}/bin/docker"
PATH="${work}/bin:${PATH}" scan clean
[[ "${status}" != 0 ]] || die "the scan passes without the vulnerability database"
[[ "${output}" == *"${DB_ERROR}"* ]] || die "the scan fails, but not on the database"

echo "image-scan-selftest: passed"
