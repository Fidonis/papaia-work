#!/usr/bin/env bash
# Release images of papaia-work that every build of one commit reproduces (docs/release.md):
# work-bff and work-web for linux/amd64 and linux/arm64, built with the pinned BuildKit below,
# with the commit time as SOURCE_DATE_EPOCH (file times, image times, labels) and without
# attestations in the index.
#
#   scripts/release-images.sh build             build both images into dist/release/
#   scripts/release-images.sh compare TAG       compare the build with the digests the annotated
#                                               tag TAG records
#   scripts/release-images.sh push REPO TAG...  push the same builds as REPO/papaia-work-<image>:TAG
#                                               and compare the pushed digests with the build
#   scripts/release-images.sh sbom REPO         CycloneDX SBOM of each image and platform
#
# build needs a clean working tree and no dist/release/ yet. For each image it writes an OCI
# archive with the index of both platforms (work-<image>.oci.tar), a docker archive for each
# platform (work-<image>.<arch>.tar, for the scan and the SBOM) and the build metadata;
# release-digests.txt holds the two lines the release tag carries:
#   Image-Digest-bff: sha256:<index digest of work-bff>
#   Image-Digest-web: sha256:<index digest of work-web>
# and release-manifests.txt the manifest digest of each image and platform. sbom writes
# dist/release/sbom/ with one SBOM per platform manifest (<repo with / as _>_papaia-work-<image>@
# <hex>.cdx.json), the index references to sign (sign-list.txt) and the manifest references to
# attest the SBOMs to (attest-list.txt).
set -euo pipefail

# BuildKit of the release builds: another version writes another image history, so every build
# of a release, local or in .github/workflows/docker.yml, uses this one.
BUILDKIT_IMAGE="moby/buildkit:v0.35.1@sha256:baf6138eb8c37644800c7c913fba051e840ebb9ba13eaf92d92ef9a1712d0b4c"
BUILDKIT_VERSION="v0.35.1"
# The Trivy of scripts/image-scan.sh.
TRIVY_IMAGE="docker.io/aquasec/trivy:0.76.2@sha256:8f6bb947dbc528902e11f2f5be52f7b519f6a39d5d148f41166f2040499768fb"
BUILDER="${RELEASE_BUILDER:-papaia-work-release}"
PLATFORMS="linux/amd64,linux/arm64"
ARCHES=(amd64 arm64)
IMAGES=(bff web)

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
out="${root}/dist/release"
cd "${root}"

die() {
  echo "release-images: $*" >&2
  exit 1
}

usage() {
  echo "usage: scripts/release-images.sh build | compare TAG | push REPO TAG... | sbom REPO" >&2
  exit 2
}

require_clean_tree() {
  [[ -z "$(git status --porcelain --untracked-files=all)" ]] || die "the working tree is not clean"
}

# Version, commit and commit time of the checked-out commit, the same for every build of it.
commit_values() {
  version="$(sed -n 's/^version = "\(.*\)"$/\1/p' src/work-bff/pyproject.toml)"
  revision="$(git rev-parse HEAD)"
  sde="$(git log -1 --format=%ct HEAD)"
  created="$(date -u -r "${sde}" +%Y-%m-%dT%H:%M:%SZ 2> /dev/null \
    || date -u -d "@${sde}" +%Y-%m-%dT%H:%M:%SZ)"
  [[ -n "${version}" ]] || die "src/work-bff/pyproject.toml names no version"
}

# The builder with the pinned BuildKit; created when it does not exist yet.
ensure_builder() {
  local info found
  if ! docker buildx inspect "${BUILDER}" > /dev/null 2>&1; then
    docker buildx create --name "${BUILDER}" --driver docker-container \
      --driver-opt "image=${BUILDKIT_IMAGE}" > /dev/null
  fi
  info="$(docker buildx inspect --bootstrap "${BUILDER}")"
  found="$(awk -F': *' '/^[[:space:]]*BuildKit version:/ {print $2; exit}' <<< "${info}")"
  [[ "${found}" == "${BUILDKIT_VERSION}" ]] \
    || die "builder ${BUILDER} runs BuildKit '${found}', not ${BUILDKIT_VERSION}"
}

buildx() {
  local image="$1"
  shift
  SOURCE_DATE_EPOCH="${sde}" docker buildx build --builder "${BUILDER}" \
    --provenance=false --sbom=false \
    --build-arg "SOURCE_DATE_EPOCH=${sde}" --build-arg "VERSION=${version}" \
    --build-arg "REVISION=${revision}" --build-arg "CREATED=${created}" \
    --file "docker/work-${image}.Dockerfile" "$@" .
}

# "index <digest>" and "<os>/<arch> <manifest digest>" for an OCI archive with an index,
# "manifest <digest>" for an archive of one image.
archive_digests() {
  python3 -I - "$1" << 'PY'
import json
import sys
import tarfile

with tarfile.open(sys.argv[1]) as tar:
    members = {member.name.removeprefix("./"): member for member in tar.getmembers()}

    def read(name):
        return json.load(tar.extractfile(members[name]))

    top = read("index.json")["manifests"]
    if len(top) != 1:
        sys.exit(f"{sys.argv[1]}: {len(top)} entries in index.json")
    if top[0]["mediaType"] == "application/vnd.oci.image.index.v1+json":
        print("index", top[0]["digest"])
        for entry in read("blobs/" + top[0]["digest"].replace(":", "/"))["manifests"]:
            platform = entry.get("platform", {})
            print(f"{platform.get('os')}/{platform.get('architecture')}", entry["digest"])
    else:
        print("manifest", top[0]["digest"])
PY
}

metadata_digest() {
  python3 -I -c 'import json, sys; print(json.load(open(sys.argv[1]))["containerimage.digest"])' "$1"
}

# The digest of the one line "<key> sha256:<hex>" on stdin; fails unless there is exactly one.
digest_line() {
  local key="$1" line value="" count=0
  while IFS= read -r line || [[ -n "${line}" ]]; do
    if [[ "${line}" == "${key} "* ]]; then
      count=$((count + 1))
      value="${line#"${key} "}"
    fi
  done
  [[ "${count}" == 1 && "${value}" =~ ^sha256:[0-9a-f]{64}$ ]] || return 1
  echo "${value}"
}

cmd_build() {
  local image arch digests index manifest
  require_clean_tree
  [[ ! -e "${out}" ]] || die "${out} exists; build into a fresh one"
  commit_values
  ensure_builder
  mkdir -p "${out}"
  for image in "${IMAGES[@]}"; do
    buildx "${image}" --platform "${PLATFORMS}" --metadata-file "${out}/work-${image}.metadata.json" \
      --output "type=oci,dest=${out}/work-${image}.oci.tar,rewrite-timestamp=true"
    for arch in "${ARCHES[@]}"; do
      buildx "${image}" --platform "linux/${arch}" --output \
        "type=docker,oci-mediatypes=true,name=papaia-work-${image}:release-${arch},dest=${out}/work-${image}.${arch}.tar,rewrite-timestamp=true"
    done
  done
  : > "${out}/release-digests.txt"
  : > "${out}/release-manifests.txt"
  for image in "${IMAGES[@]}"; do
    digests="$(archive_digests "${out}/work-${image}.oci.tar")"
    index="$(awk '$1 == "index" {print $2}' <<< "${digests}")"
    [[ "${index}" =~ ^sha256:[0-9a-f]{64}$ ]] || die "work-${image}: the OCI archive has no index"
    [[ "$(metadata_digest "${out}/work-${image}.metadata.json")" == "${index}" ]] \
      || die "work-${image}: the build metadata name another digest than the archive"
    echo "Image-Digest-${image}: ${index}" >> "${out}/release-digests.txt"
    for arch in "${ARCHES[@]}"; do
      manifest="$(awk -v platform="linux/${arch}" '$1 == platform {print $2}' <<< "${digests}")"
      [[ "${manifest}" =~ ^sha256:[0-9a-f]{64}$ ]] || die "work-${image}: no linux/${arch} manifest"
      [[ "$(archive_digests "${out}/work-${image}.${arch}.tar")" == "manifest ${manifest}" ]] \
        || die "work-${image}: the linux/${arch} archive is not the manifest ${manifest}"
      echo "papaia-work-${image} linux/${arch} ${manifest}" >> "${out}/release-manifests.txt"
    done
  done
  cat "${out}/release-digests.txt" "${out}/release-manifests.txt"
}

cmd_compare() {
  local tag="$1" message image recorded built status=0
  [[ "$(git cat-file -t "refs/tags/${tag}" 2> /dev/null || true)" == tag ]] \
    || die "${tag} is not an annotated tag"
  [[ -f "${out}/release-digests.txt" ]] || die "no build: ${out}/release-digests.txt is missing"
  message="$(git cat-file tag "refs/tags/${tag}")"
  for image in "${IMAGES[@]}"; do
    recorded="$(digest_line "Image-Digest-${image}:" <<< "${message}")" \
      || die "tag ${tag} needs exactly one line 'Image-Digest-${image}: sha256:<hex>'"
    built="$(digest_line "Image-Digest-${image}:" < "${out}/release-digests.txt")" \
      || die "${out}/release-digests.txt has no digest of work-${image}"
    if [[ "${recorded}" == "${built}" ]]; then
      echo "work-${image}: ${built}, as tag ${tag} records"
    else
      echo "release-images: work-${image}: built ${built}, tag ${tag} records ${recorded}" >&2
      status=1
    fi
  done
  return "${status}"
}

cmd_push() {
  local repo="$1" tag image names pushed built
  shift
  [[ "${repo}" =~ ^[a-z0-9.-]+(:[0-9]+)?(/[a-z0-9._-]+)+$ ]] || die "not a repository: ${repo}"
  for tag in "$@"; do
    [[ "${tag}" =~ ^[A-Za-z0-9_][A-Za-z0-9._-]{0,127}$ ]] || die "not a tag: ${tag}"
  done
  [[ -f "${out}/release-digests.txt" ]] || die "no build: ${out}/release-digests.txt is missing"
  require_clean_tree
  commit_values
  ensure_builder
  for image in "${IMAGES[@]}"; do
    names=""
    for tag in "$@"; do
      names+="${names:+,}${repo}/papaia-work-${image}:${tag}"
    done
    buildx "${image}" --platform "${PLATFORMS}" --metadata-file "${out}/work-${image}.push.json" \
      --output "type=registry,\"name=${names}\",rewrite-timestamp=true"
    pushed="$(metadata_digest "${out}/work-${image}.push.json")"
    built="$(digest_line "Image-Digest-${image}:" < "${out}/release-digests.txt")"
    [[ "${pushed}" == "${built}" ]] || die "work-${image}: pushed ${pushed}, built ${built}"
    echo "${repo}/papaia-work-${image}@${pushed}"
  done
}

cmd_sbom() {
  local repo="$1" image arch name digest file
  [[ "${repo}" =~ ^[a-z0-9.-]+(:[0-9]+)?(/[a-z0-9._-]+)+$ ]] || die "not a repository: ${repo}"
  [[ -f "${out}/release-manifests.txt" ]] || die "no build: ${out}/release-manifests.txt is missing"
  [[ ! -e "${out}/sbom" ]] || die "${out}/sbom exists"
  mkdir "${out}/sbom"
  : > "${out}/sbom/sign-list.txt"
  : > "${out}/sbom/attest-list.txt"
  for image in "${IMAGES[@]}"; do
    name="${repo}/papaia-work-${image}"
    echo "${name}@$(digest_line "Image-Digest-${image}:" < "${out}/release-digests.txt")" \
      >> "${out}/sbom/sign-list.txt"
    for arch in "${ARCHES[@]}"; do
      digest="$(awk -v image="papaia-work-${image}" -v platform="linux/${arch}" \
        '$1 == image && $2 == platform {print $3}' "${out}/release-manifests.txt")"
      [[ "${digest}" =~ ^sha256:[0-9a-f]{64}$ ]] || die "no linux/${arch} manifest of work-${image}"
      file="${name//\//_}@${digest#sha256:}.cdx.json"
      docker run --rm --network none --user "$(id -u):$(id -g)" -e HOME=/tmp \
        -v "${out}:/release" "${TRIVY_IMAGE}" image --quiet --skip-version-check \
        --input "/release/work-${image}.${arch}.tar" --format cyclonedx \
        --output "/release/sbom/${file}"
      echo "${name}@${digest}" >> "${out}/sbom/attest-list.txt"
    done
  done
  cat "${out}/sbom/sign-list.txt" "${out}/sbom/attest-list.txt"
}

case "${1:-}" in
  build)
    (($# == 1)) || usage
    cmd_build
    ;;
  compare)
    (($# == 2)) || usage
    cmd_compare "$2"
    ;;
  push)
    (($# >= 3)) || usage
    shift
    cmd_push "$@"
    ;;
  sbom)
    (($# == 2)) || usage
    cmd_sbom "$2"
    ;;
  *) usage ;;
esac
