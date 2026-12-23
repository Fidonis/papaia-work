#!/usr/bin/env bash
# What a job of the workflow Image scan has to do, written as outputs of its step:
#   scan=true|false  whether the images are built and scanned
#   ref=<branch>     the branch to check out and scan; empty for the checked-out commit
#
# TARGET names the job:
#   change   a pull request: scan when it changes what goes into an image or how it is scanned;
#            the checkout is GitHub's merge commit, whose first parent is the base branch
#   default  the default branch of origin
#   release  the newest releases/<x.y.z> branch of origin
set -euo pipefail

# What the Dockerfiles copy (tests/work-bff/test_ci_image_scan.py compares), the Dockerfiles and
# their ignore file, and everything that takes part in the scan. The optional quote: git prints a
# name with '"', '\' or a control character as "src/...".
IMAGE_INPUTS='^"?(docker/|src/|vendor/|security/|\.dockerignore$|package\.json$|package-lock\.json$|kit\.lock$|scripts/(image-scan|image-scan-selftest|release-images)\.sh$|\.github/scripts/(image-scan-plan|check-docker-hub-sign-in)\.sh$|\.github/workflows/image-scan\.yml$)'

die() {
  echo "image-scan-plan: $*" >&2
  exit 1
}

scan=true
ref=""
case "${TARGET:-}" in
  change)
    git rev-parse --verify --quiet 'HEAD^2' > /dev/null \
      || die "HEAD is not the merge commit of a pull request"
    # Without rename detection, a file moved away from an image counts with its old path.
    changed="$(git -c core.quotePath=false diff --name-only --no-renames 'HEAD^1' HEAD)"
    # Exit status 1 alone means "no match": a failing grep is not "nothing to scan".
    found=0
    grep -Eq "${IMAGE_INPUTS}" <<< "${changed}" || found=$?
    case "${found}" in
      0) ;;
      1) scan=false ;;
      *) die "grep failed on the changed files with exit status ${found}" ;;
    esac
    ;;
  default)
    heads="$(git ls-remote --symref origin HEAD)"
    ref="$(awk '$1 == "ref:" {sub("^refs/heads/", "", $2); print $2}' <<< "${heads}")"
    [[ -n "${ref}" ]] || die "origin names no default branch"
    ;;
  release)
    heads="$(git ls-remote --heads origin 'releases/*')"
    ref="$(awk '{sub("^refs/heads/", "", $2); print $2}' <<< "${heads}" \
      | { grep -E '^releases/[0-9]+\.[0-9]+\.[0-9]+$' || true; } | sort -V | tail -n 1)"
    [[ -n "${ref}" ]] || die "origin has no releases/<x.y.z> branch"
    ;;
  *) die "TARGET is change, default or release, not '${TARGET:-}'" ;;
esac
printf 'scan=%s\nref=%s\n' "${scan}" "${ref}" | tee -a "${GITHUB_OUTPUT:-/dev/null}"
