# Releases

A release of papaia-work is a version tag `v<major>.<minor>.<patch>` on `main`, two images and a
GitHub release.

## Steps

1. The version is the same in `src/work-bff/pyproject.toml`, `src/work-bff/work_bff/__init__.py`
   and `src/work-web/package.json`, and `CHANGELOG.md` has a dated section for it
   (`## [0.1.0] - 2026-12-06`).
2. `main` moves to the release commit and the annotated tag `v<version>` points at it.
3. The tag starts the workflow `Docker` (`.github/workflows/docker.yml`). It checks the versions,
   scans a linux/amd64 build of each image for fixable HIGH and CRITICAL vulnerabilities and for
   secrets (`scripts/image-scan.sh`), and then pushes for linux/amd64 and linux/arm64, each with
   an SBOM and provenance:
   - `ghcr.io/fidonis/papaia-work-bff:<version>` and `:<major>.<minor>`
   - `ghcr.io/fidonis/papaia-work-web:<version>` and `:<major>.<minor>`
   - `latest` for the highest version

   The job summary and the log line `DIGEST` name the index digest of each image.
4. The key holder signs both index digests with the release key of the papaia platform. The
   signatures go to `ghcr.io/fidonis/papaia-signatures`, where the papaia core looks for them.
5. The GitHub release carries the changelog section, the two digests and the public key
   `cosign.pub`.

## Verify an image

With [cosign](https://github.com/sigstore/cosign) 2 and `cosign.pub` from the GitHub release:

```sh
COSIGN_REPOSITORY=ghcr.io/fidonis/papaia-signatures \
  cosign verify --key cosign.pub ghcr.io/fidonis/papaia-work-bff@sha256:<digest>
```

Use the digest from the release notes, not a tag: a tag can move, a digest cannot.
