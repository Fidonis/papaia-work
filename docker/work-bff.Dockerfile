# work-bff: back end for the front end of papaia-work, with work-engine. It writes every
# document and links the front end's files from the Vite manifest of the build work-web serves.
# Build from the repository root:  docker build -f docker/work-bff.Dockerfile .
ARG NODE_IMAGE=node:22.23.5-alpine3.23@sha256:6868d4695b947ee120bffaa463fecd68cde370d7bfec92955e7c8ac576b4f475
ARG PYTHON_IMAGE=python:3.12-slim-bookworm@sha256:935c3c5b12357a7e10caa9c1e6ca5692344d97cf229832ef584be2cec9fc03df
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.11.28@sha256:0f36cb9361a3346885ca3677e3767016687b5a170c1a6b88465ec14aefec90aa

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

FROM ${UV_IMAGE} AS uv

FROM ${PYTHON_IMAGE} AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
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
RUN uv sync --locked --no-dev --no-editable

FROM ${PYTHON_IMAGE}
LABEL org.opencontainers.image.title="papaia-work-bff" \
      org.opencontainers.image.description="papaia-work: sign-in, sessions, documents, conversations and the conversation engine" \
      org.opencontainers.image.licenses="MIT" \
      org.opencontainers.image.vendor="Fidonis GmbH and contributors" \
      de.fidonis.platform-kit="0.2.0"
RUN groupadd --system --gid 999 work \
 && useradd --system --uid 999 --gid work --no-create-home --shell /usr/sbin/nologin work
COPY --from=build /opt/venv /opt/venv
COPY --from=web /build/src/work-web/dist/.vite/manifest.json /opt/work-web/manifest.json
ENV PATH=/opt/venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    WORK_LISTEN_PORT=8000 \
    WORK_WEB_MANIFEST=/opt/work-web/manifest.json
USER 999:999
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=3s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=2)"]
ENTRYPOINT ["papaia-work-bff"]
