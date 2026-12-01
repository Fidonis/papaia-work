# work-web: the front end of papaia-work, served by nginx, with /api and /auth forwarded to work-bff.
# Build from the repository root:  docker build -f docker/work-web.Dockerfile .
ARG NODE_IMAGE=node:22.23.5-alpine3.23@sha256:6868d4695b947ee120bffaa463fecd68cde370d7bfec92955e7c8ac576b4f475
ARG NGINX_IMAGE=nginxinc/nginx-unprivileged:1.29.3-alpine@sha256:5aea7cc516b419e3526f47dd1531be31a56a046cfe44754d94f9383e13e2ee99

FROM ${NODE_IMAGE} AS build
WORKDIR /build
ENV CI=true \
    npm_config_fund=false \
    npm_config_audit=false \
    npm_config_update_notifier=false
# The lock file belongs to the npm workspace at the repository root; only the front end's
# dependencies are installed.
COPY package.json package-lock.json ./
COPY src/work-web/package.json src/work-web/
RUN npm ci --ignore-scripts --workspace src/work-web
COPY src/work-web/ src/work-web/
RUN npm run build --workspace src/work-web

FROM ${NGINX_IMAGE}
LABEL org.opencontainers.image.title="papaia-work-web" \
      org.opencontainers.image.description="papaia-work: shell, chat and analysis modules, personal settings" \
      org.opencontainers.image.licenses="MIT" \
      org.opencontainers.image.vendor="Fidonis GmbH and contributors"
COPY docker/nginx/default.conf.template /etc/nginx/templates/default.conf.template
COPY --from=build /build/src/work-web/dist/ /usr/share/nginx/html/
ENV WORK_BFF_UPSTREAM=http://work-bff:8000
EXPOSE 8080
HEALTHCHECK --interval=10s --timeout=3s --retries=3 \
  CMD ["wget", "-q", "-O", "/dev/null", "http://127.0.0.1:8080/healthz"]
