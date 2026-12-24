# work-bff: back end for the front end of papaia-work, with work-engine. It writes every
# document and links the front end's files from the Vite manifest of the build work-web serves.
# Build from the repository root:  docker build -f docker/work-bff.Dockerfile .
ARG NODE_IMAGE=node:22.23.5-alpine3.23@sha256:6868d4695b947ee120bffaa463fecd68cde370d7bfec92955e7c8ac576b4f475
ARG PYTHON_IMAGE=python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.11.28@sha256:0f36cb9361a3346885ca3677e3767016687b5a170c1a6b88465ec14aefec90aa

# --- web build: identical in work-web.Dockerfile and work-bff.Dockerfile ---
# work-web serves the files of this build and work-bff links them from its manifest, so both
# images build the front end the same way (tests/work-bff/test_images.py compares the stages).
# The build's files do not depend on the platform: the stage runs on the build platform, so
# no platform of a release runs npm under emulation.
FROM --platform=$BUILDPLATFORM ${NODE_IMAGE} AS web
WORKDIR /build
ENV CI=true \
    npm_config_fund=false \
    npm_config_audit=false \
    npm_config_update_notifier=false
# The lock file belongs to the npm workspace at the repository root; only the front end's
# dependencies are installed, @papaia/kit from the vendored package.
COPY package.json package-lock.json ./
COPY src/work-web/package.json src/work-web/
COPY vendor/papaia-kit/ vendor/papaia-kit/
RUN npm ci --ignore-scripts --workspace src/work-web
COPY src/work-web/ src/work-web/
RUN npm run build --workspace src/work-web
# --- end of the web build ---

FROM ${UV_IMAGE} AS uv

FROM ${PYTHON_IMAGE} AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=0 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv
# The project keeps the repository's layout, so that the path source of the vendored
# papaia-kit wheel (../../vendor/papaia-kit/...) resolves.
WORKDIR /build/src/work-bff
COPY vendor/papaia-kit/ /build/vendor/papaia-kit/
COPY src/work-bff/pyproject.toml src/work-bff/uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY src/work-bff/work_bff ./work_bff
COPY docker/reproducible_venv.py /tmp/reproducible_venv.py
# Two builds of one commit give the same environment (docs/release.md): the install times uv
# records for the path packages are removed, and the bytecode is compiled after the install with
# the hash of each source instead of its modification time, which differs from clone to clone.
# The image never changes its sources, so the hashes are not checked at import.
RUN uv sync --locked --no-dev --no-editable \
 && python -I /tmp/reproducible_venv.py /opt/venv \
 && python -I -m compileall -q -j 0 --invalidation-mode unchecked-hash \
    /opt/venv/lib/python3.12/site-packages

FROM ${PYTHON_IMAGE}
LABEL org.opencontainers.image.title="papaia-work-bff" \
      org.opencontainers.image.description="papaia-work: sign-in, sessions, documents, conversations and the conversation engine" \
      org.opencontainers.image.licenses="MIT" \
      org.opencontainers.image.vendor="Fidonis GmbH and contributors" \
      de.fidonis.platform-kit="0.4.0"
# Debian security fixes the pinned base does not carry yet: libpam-modules, libpam-modules-bin,
# libpam-runtime and libpam0g 1.5.2-6+deb12u3 (CVE-2025-6020), libzstd1 1.5.4+dfsg2-5+deb12u1
# (CVE-2026-124851), zlib1g 1:1.2.13.dfsg-1+deb12u1 (CVE-2026-85091), libc6 and libc-bin
# 2.36-9+deb12u15 (CVE-2026-136270), bsdutils, libblkid1, libmount1, libsmartcols1,
# libuuid1, mount, util-linux and util-linux-extra 2.38.1-5+deb12u4 (CVE-2026-53613) and login
# and passwd 1:4.13.1+dfsg1-0+deb12u1 (CVE-2026-150246), all from bookworm-security. The step upgrades exactly these packages; a version the archive no longer
# serves fails the build. It removes the package lists, logs and caches apt and dpkg write, and
# the log in which update-alternatives (run by the util-linux upgrade) records the time of the
# build, so builds of one commit stay alike. Remove it once the base digest carries them.
RUN apt-get update \
 && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends --only-upgrade \
    libpam-modules=1.5.2-6+deb12u3 \
    libpam-modules-bin=1.5.2-6+deb12u3 \
    libpam-runtime=1.5.2-6+deb12u3 \
    libpam0g=1.5.2-6+deb12u3 \
    libzstd1=1.5.4+dfsg2-5+deb12u1 \
    zlib1g=1:1.2.13.dfsg-1+deb12u1 \
    libc6=2.36-9+deb12u15 \
    libc-bin=2.36-9+deb12u15 \
    bsdutils=1:2.38.1-5+deb12u4 \
    libblkid1=2.38.1-5+deb12u4 \
    libmount1=2.38.1-5+deb12u4 \
    libsmartcols1=2.38.1-5+deb12u4 \
    libuuid1=2.38.1-5+deb12u4 \
    mount=2.38.1-5+deb12u4 \
    util-linux=2.38.1-5+deb12u4 \
    util-linux-extra=2.38.1-5+deb12u4 \
    login=1:4.13.1+dfsg1-0+deb12u1 \
    passwd=1:4.13.1+dfsg1-0+deb12u1 \
 && apt-get clean \
 && rm -rf /var/lib/apt/lists/* /var/cache/apt/*.bin /var/log/apt /var/log/dpkg.log \
    /var/log/alternatives.log /var/cache/debconf/*-old /var/lib/dpkg/*-old \
    /var/cache/ldconfig/aux-cache
# useradd writes the day of the last password change into /etc/shadow; with SOURCE_DATE_EPOCH
# (the commit time, passed by scripts/release-images.sh) it writes the commit's day on any day.
ARG SOURCE_DATE_EPOCH
RUN groupadd --system --gid 999 work \
 && useradd --system --uid 999 --gid work --no-create-home --shell /usr/sbin/nologin work \
 && install -d -o 999 -g 999 -m 0700 /var/lib/papaia-work /var/lib/papaia-work/erasure
COPY --from=build /opt/venv /opt/venv
COPY --from=web /build/src/work-web/dist/.vite/manifest.json /opt/work-web/manifest.json
ENV PATH=/opt/venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    WORK_LISTEN_PORT=8000 \
    WORK_WEB_MANIFEST=/opt/work-web/manifest.json
# Version, commit and commit time (scripts/release-images.sh passes them); the defaults mark a
# build outside a release. Last in the stage, so that a new commit changes no layer above.
ARG VERSION=dev
ARG REVISION=unknown
ARG CREATED=1970-01-01T00:00:00Z
LABEL org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.revision="${REVISION}" \
      org.opencontainers.image.created="${CREATED}" \
      org.opencontainers.image.source="https://github.com/Fidonis/papaia-work" \
      org.opencontainers.image.url="https://github.com/Fidonis/papaia-work"
USER 999:999
EXPOSE 8000
# /healthz on the own port, over https while WORK_TLS_CERT_FILE and WORK_TLS_KEY_FILE are set.
# The start period: work-db is migrated before the first answer, which takes minutes on a large
# history, and work-web waits for a healthy work-bff.
HEALTHCHECK --interval=10s --timeout=3s --retries=3 --start-period=600s \
  CMD ["python", "-m", "work_bff.healthcheck"]
ENTRYPOINT ["papaia-work-bff"]
