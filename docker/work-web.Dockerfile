# work-web: nginx with the front end's build and the kit's files; everything else, every
# document included, is forwarded to work-bff.
# Build from the repository root:  docker build -f docker/work-web.Dockerfile .
ARG NODE_IMAGE=node:22.23.5-alpine3.23@sha256:6868d4695b947ee120bffaa463fecd68cde370d7bfec92955e7c8ac576b4f475
ARG NGINX_IMAGE=nginxinc/nginx-unprivileged:1.29.3-alpine@sha256:5aea7cc516b419e3526f47dd1531be31a56a046cfe44754d94f9383e13e2ee99

# --- web build: identical in work-web.Dockerfile and work-bff.Dockerfile ---
# work-web serves the files of this build and work-bff links them from its manifest, so both
# images build the front end the same way (tests/work-bff/test_images.py compares the stages).
FROM ${NODE_IMAGE} AS web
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
# kit.lock first, below the path its frame links (/_kit/<version>/).
FROM ${NODE_IMAGE} AS kit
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

FROM ${NGINX_IMAGE}
LABEL org.opencontainers.image.title="papaia-work-web" \
      org.opencontainers.image.description="papaia-work: the front end's build and the kit's files, in front of work-bff" \
      org.opencontainers.image.licenses="MIT" \
      org.opencontainers.image.vendor="Fidonis GmbH and contributors"
COPY docker/nginx/default.conf.template /etc/nginx/templates/default.conf.template
# Only the files nginx serves: no manifest (.vite/), which work-bff carries.
COPY --from=web /build/src/work-web/dist/assets/ /usr/share/nginx/html/assets/
COPY --from=web /build/src/work-web/dist/favicon.svg /build/src/work-web/dist/theme-init.js /usr/share/nginx/html/
COPY --from=kit /kit/html/_kit/ /usr/share/nginx/html/_kit/
ENV WORK_BFF_UPSTREAM=http://work-bff:8000 \
    WORK_OIDC_ISSUER=""
EXPOSE 8080
HEALTHCHECK --interval=10s --timeout=3s --retries=3 \
  CMD ["wget", "-q", "-O", "/dev/null", "http://127.0.0.1:8080/healthz"]
