# work-web: nginx with the front end's build and the kit's files; everything else, every
# document included, is forwarded to work-bff.
# Build from the repository root:  docker build -f docker/work-web.Dockerfile .
ARG NODE_IMAGE=node:22.23.5-alpine3.23@sha256:6868d4695b947ee120bffaa463fecd68cde370d7bfec92955e7c8ac576b4f475
ARG NGINX_IMAGE=nginxinc/nginx-unprivileged:1.31.7-alpine3.24-slim@sha256:a8cb0f33d51fa107c96fd2bd3a71aaf564ec131e9d2bdf8700944f0ed8b170d7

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

# The kit's stylesheets, scripts, fonts and symbols from the vendored wheel, checked against
# kit.lock first, below the path its frame links (/_kit/<version>/). Files only, so on the
# build platform as well.
FROM --platform=$BUILDPLATFORM ${NODE_IMAGE} AS kit
WORKDIR /kit
COPY kit.lock ./
COPY vendor/papaia-kit/ vendor/papaia-kit/
RUN set -eu; \
    version="$(sed -n 's/^version = "\(.*\)"$/\1/p' kit.lock)"; \
    wheel="vendor/papaia-kit/${version}/papaia_kit-${version}-py3-none-any.whl"; \
    digest="$(sed -n "\#^path = \"${wheel}\"\$#{n;s/^sha256 = \"\([0-9a-f]\{64\}\)\"\$/\1/p;}" kit.lock)"; \
    test -n "${version}" && test -n "${digest}"; \
    printf '%s  %s\n' "${digest}" "${wheel}" > wheel.sha256; \
    sha256sum -c wheel.sha256; \
    unzip -q "${wheel}" 'papaia_kit/_data/dist/*' -d unpacked; \
    mkdir -p "html/_kit/${version}"; \
    for folder in css js fonts icons; do \
      cp -R "unpacked/papaia_kit/_data/dist/${folder}" "html/_kit/${version}/"; \
    done

# Alpine security fixes the pinned nginx base does not carry yet: busybox, busybox-binsh and
# ssl_client 1.37.0-r35 (CVE-2026-140044, CVE-2026-38753, CVE-2026-38754, CVE-2026-124747),
# libcrypto3 and libssl3 3.5.10-r0 (CVE-2026-107494, CVE-2026-124709), musl and musl-utils
# 1.2.6-r3 (CVE-2026-107891) and zlib 1.4-r0 (CVE-2026-85091). Alpine publishes per
# architecture: aarch64 still serves busybox 1.37.0-r32 (CVE-2026-140044 only), so the version
# of busybox is set per platform until r35 is there as well. The alpine-fixes stage runs on the
# build platform: apk fetches exactly these versions for the target architecture from the
# Alpine repositories of the base, checks them with the base's signing keys and installs them
# into a copy of the target base without running any of their programs; only the files of the
# packages and the apk database reach the final stage. A version the repositories no longer
# serve fails the build. Remove the two stages and the COPY from alpine-fixes once the base
# digest carries these versions.
FROM ${NGINX_IMAGE} AS alpine-base

FROM --platform=$BUILDPLATFORM ${NGINX_IMAGE} AS alpine-fixes
ARG TARGETARCH
# Only this stage runs as root, to install into the copy of the base; the final stage keeps the
# base's unprivileged user.
# hadolint ignore=DL3002
USER 0
COPY --from=alpine-base / /target/
RUN set -eu; \
    case "$TARGETARCH" in \
        amd64) arch=x86_64; busybox=1.37.0-r35 ;; \
        arm64) arch=aarch64; busybox=1.37.0-r32 ;; \
        *) echo "unsupported platform $TARGETARCH" >&2; exit 1 ;; \
    esac; \
    test "$(cat /target/etc/apk/arch)" = "$arch"; \
    apk add --root=/target --arch="$arch" --no-scripts --no-cache --no-interactive \
        "busybox=$busybox" \
        "busybox-binsh=$busybox" \
        "ssl_client=$busybox" \
        "libcrypto3=3.5.10-r0" \
        "libssl3=3.5.10-r0" \
        "musl=1.2.6-r3" \
        "musl-utils=1.2.6-r3" \
        "zlib=1.4-r0"; \
    mkdir /out; \
    for package in busybox busybox-binsh ssl_client libcrypto3 libssl3 musl musl-utils zlib; do \
        apk info --root=/target -L "$package" > "/tmp/$package.files"; \
        { \
            read -r _header; \
            while read -r path; do \
                if [ -n "$path" ]; then cp -a --parents "/target/$path" /out/; fi; \
            done; \
        } < "/tmp/$package.files"; \
    done; \
    cp -a --parents /target/lib/apk/db/installed /out/

FROM ${NGINX_IMAGE}
LABEL org.opencontainers.image.title="papaia-work-web" \
      org.opencontainers.image.description="papaia-work: the front end's build and the kit's files, in front of work-bff" \
      org.opencontainers.image.licenses="MIT" \
      org.opencontainers.image.vendor="Fidonis GmbH and contributors"
# The fixed Alpine packages (the alpine-fixes stage).
COPY --from=alpine-fixes /out/target/ /
COPY docker/nginx/default.conf.template /etc/nginx/templates/default.conf.template
# Sourced by the entrypoint before the template is rendered: TLS of the listener and towards
# work-bff (WORK_TLS_CERT_FILE, WORK_TLS_KEY_FILE, WORK_BFF_CA_FILE).
COPY --chmod=0755 docker/nginx/work-tls.envsh /docker-entrypoint.d/15-work-tls.envsh
# Sourced as well: the name servers and the address of work-bff (WORK_BFF_UPSTREAM).
COPY --chmod=0755 docker/nginx/work-upstream.envsh /docker-entrypoint.d/16-work-upstream.envsh
COPY --chmod=0755 docker/nginx/healthcheck.sh /usr/local/bin/work-web-healthcheck
# Only the files nginx serves: no manifest (.vite/), which work-bff carries.
COPY --from=web /build/src/work-web/dist/assets/ /usr/share/nginx/html/assets/
COPY --from=web /build/src/work-web/dist/favicon.svg /usr/share/nginx/html/
COPY --from=kit /kit/html/_kit/ /usr/share/nginx/html/_kit/
ENV WORK_BFF_UPSTREAM=http://work-bff:8000 \
    WORK_OIDC_ISSUER=""
# Version, commit and commit time (scripts/release-images.sh passes them); the defaults mark a
# build outside a release. They also replace the labels of the nginx base. Last in the stage, so
# that a new commit changes no layer above.
ARG VERSION=dev
ARG REVISION=unknown
ARG CREATED=1970-01-01T00:00:00Z
LABEL org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.revision="${REVISION}" \
      org.opencontainers.image.created="${CREATED}" \
      org.opencontainers.image.source="https://github.com/Fidonis/papaia-work" \
      org.opencontainers.image.url="https://github.com/Fidonis/papaia-work"
EXPOSE 8080
HEALTHCHECK --interval=10s --timeout=3s --retries=3 \
  CMD ["work-web-healthcheck"]
