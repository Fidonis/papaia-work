# Releases

A release of papaia-work is a version tag `v<major>.<minor>.<patch>` on `main`, two images and a
GitHub release. Every build of one commit gives the same images, so the digests of a release are
known before anything is pushed: the release tag records them, the release job pushes only what
matches, and anyone can rebuild the images from the tag and get the same digests.

## Reproducible images

`scripts/release-images.sh build` builds work-bff and work-web for linux/amd64 and linux/arm64
from the checked-out commit into `dist/release/`:

- with the BuildKit pinned in the script, in its own builder (`papaia-work-release`);
- with the commit time as `SOURCE_DATE_EPOCH`, so file times, image times and the label
  `org.opencontainers.image.created` follow the commit; the labels `version` and `revision` name
  the version and the commit;
- without attestations in the index (no SBOM, no provenance from the build); the SBOMs come
  separately and are attested to the images (below);
- the bytecode of work-bff compiled from hashes of the sources, and without the install times uv
  records (`docker/reproducible_venv.py`).
- the front end's build and the kit's files on the build platform (`--platform=$BUILDPLATFORM`):
  they do not depend on the platform, and npm never runs under emulation, where `npm ci` of the
  arm64 build could hang.

It writes `release-digests.txt` with the index digest of each image and
`release-manifests.txt` with the manifest digest of each image and platform. The build needs a
clean working tree and a fresh `dist/release/`; a fresh clone is the safest place.

## Image scans before a release

The workflow `Image scan` (`.github/workflows/image-scan.yml`) builds both images for both
platforms with `scripts/release-images.sh build` and scans them with `scripts/image-scan.sh`, so
that a finding shows up before the release tag is set:

- **Pull requests** that change what goes into an image (`docker/`, `src/`, `vendor/`, the npm
  files, `kit.lock`, `.dockerignore`) or how it is scanned (`security/`, the scripts and the
  workflow). Every pull request reports the check `Image scan`; for other changes it passes
  without building.
- **Every night** for the default branch and the newest `releases/<x.y.z>` branch, because a new
  advisory needs no change in the repository. GitHub runs a schedule from the default branch
  only: the nightly scan starts once the workflow is on `main`, and from there it can also be
  started by hand. GitHub suspends the schedule of a public repository after 60 days without
  activity.

Every scan loads the vulnerability database anew and fails when it cannot. Before the images, each
run scans two seeded ones (`scripts/image-scan-selftest.sh`): an image with a fixable HIGH
finding has to fail, and the scan has to fail without a database.

The scan sees what the images hold. The front end reaches them as a built bundle, so its npm
packages are not scanned and an advisory against one of them does not show up here. A change of the
npm files still scans the images, as their build runs on these files.

A finding is fixed before the release: update the pinned base image, package or lock file in a
pull request. That pull request scans the images it changes.

## Steps

1. The version is the same in `src/work-bff/pyproject.toml`, `src/work-bff/work_bff/__init__.py`
   and `src/work-web/package.json`, and `CHANGELOG.md` has a dated section for it
   (`## [0.1.0] - 2026-12-06`).
2. In a fresh clone of the release commit: `scripts/release-images.sh build`.
3. `main` moves to the release commit and the annotated tag `v<version>` points at it. The tag
   message carries the two lines of `dist/release/release-digests.txt`:

   ```sh
   git tag --annotate "v<version>" --message "papaia-work <version>" \
     --message "$(cat dist/release/release-digests.txt)"
   ```

4. The tag starts the workflow `Docker` (`.github/workflows/docker.yml`). It checks the versions,
   builds the same commit with `scripts/release-images.sh build`, scans both platforms of each
   image for fixable HIGH and CRITICAL vulnerabilities and for secrets
   (`scripts/image-scan.sh`) and compares the digests with the tag
   (`scripts/release-images.sh compare`). Only when they match it pushes the same builds and
   compares the pushed digests once more. The job stops after 30 minutes:
   - `ghcr.io/fidonis/papaia-work-bff:<version>` and `:<major>.<minor>`
   - `ghcr.io/fidonis/papaia-work-web:<version>` and `:<major>.<minor>`
   - `latest` for the highest version

   The job summary names the index digests and the manifest digests; the artifact
   `release-v<version>` holds them with a CycloneDX SBOM of each image and platform
   (`scripts/release-images.sh sbom`).
5. The key holder signs both index digests and attests each SBOM to its manifest digest with the
   release key of the papaia platform. Signatures and attestations go to
   `ghcr.io/fidonis/papaia-signatures`, where the papaia core looks for them. As the digests are
   known from step 2, the images to be released can be pinned and checked before the tag.
6. The GitHub release carries the changelog section, the two digests and the public key
   `cosign.pub`.

## Verify an image

With [cosign](https://github.com/sigstore/cosign) 2 and `cosign.pub` from the GitHub release:

```sh
COSIGN_REPOSITORY=ghcr.io/fidonis/papaia-signatures \
  cosign verify --key cosign.pub ghcr.io/fidonis/papaia-work-bff@sha256:<digest>
```

The SBOM of one platform, from its manifest digest (the job summary of the release run):

```sh
COSIGN_REPOSITORY=ghcr.io/fidonis/papaia-signatures \
  cosign verify-attestation --key cosign.pub --type cyclonedx \
  ghcr.io/fidonis/papaia-work-bff@sha256:<manifest digest>
```

Use the digest from the release notes, not a tag: a tag can move, a digest cannot.

## Rebuild a release

In a fresh clone, check out the tag and build:

```sh
git checkout v<version>
scripts/release-images.sh build
git cat-file tag v<version>
```

`dist/release/release-digests.txt` names the same digests as the tag message and the release.
