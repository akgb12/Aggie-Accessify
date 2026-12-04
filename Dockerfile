# syntax=docker/dockerfile:1
# Aggie Accessify images, all built from this one file:
#   app   the Django API and the task worker, with every program the pipeline runs
#   test  app plus the test tools and tests; CI runs the suites in it
#   web   Caddy, serving the built frontend and passing /api to the app

ARG PYTHON_IMAGE=python:3.12-slim-trixie
ARG NODE_IMAGE=node:22-slim
ARG CADDY_IMAGE=caddy:2.11-alpine
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.12.23

FROM ${UV_IMAGE} AS uv

# ---- system: Python, the pipeline's programs and uv ----
FROM ${PYTHON_IMAGE} AS system
COPY infra/docker/apt-packages.txt /tmp/apt-packages.txt
RUN apt-get update \
    && grep -v '^\s*#' /tmp/apt-packages.txt | xargs apt-get install -y --no-install-recommends \
    && rm -rf /var/lib/apt/lists/* /tmp/apt-packages.txt
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv \
    PATH=/app/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1
WORKDIR /app

# ---- app ----
FROM system AS app
# Dependencies first, so a code change does not reinstall them
COPY pyproject.toml uv.lock ./
COPY backend/pyproject.toml backend/pyproject.toml
COPY pipeline/pyproject.toml pipeline/pyproject.toml
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-workspace
COPY backend backend
COPY pipeline/src pipeline/src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev
# Runs as a plain user; LibreOffice keeps its profile in the home folder
RUN useradd --create-home --uid 10001 app \
    && mkdir -p /app/.cache /app/runs \
    && chown -R app:app /app/.cache /app/runs
USER app
# Two processes with eight threads each: requests mostly wait on the database, storage or a
# slow upload, so threads rather than processes let many people use the site at once, and the
# heavy work runs in the workers, not here. Oversized request lines and headers are refused,
# each process is replaced after a couple of thousand requests so no slow leak builds up, and a
# stop lets requests in flight finish. A server can change it in production.env.
ENV HOME=/home/app \
    DJANGO_DEBUG=false \
    MODEL_PROVIDER=fake \
    GUNICORN_CMD_ARGS="--workers 2 --threads 8 --timeout 120 --graceful-timeout 30 --max-requests 2000 --max-requests-jitter 200 --limit-request-line 8190 --limit-request-fields 100 --limit-request-field_size 8190 --access-logfile -"
EXPOSE 8000
CMD ["gunicorn", "config.wsgi:application", "--chdir", "backend", "--bind", "0.0.0.0:8000"]

# ---- test ----
FROM app AS test
USER root
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --all-packages
COPY conftest.py ./
COPY pipeline/tests pipeline/tests
RUN chown -R app:app /app/pipeline/tests
USER app
# Tests run with development settings, as they do on a laptop
ENV DJANGO_DEBUG=true \
    DJANGO_SETTINGS_MODULE=config.test_settings
CMD ["pytest", "-q"]

# ---- frontend ----
FROM ${NODE_IMAGE} AS frontend
WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN --mount=type=cache,target=/root/.npm npm ci
COPY frontend ./
# The app calls the API on its own site, under /api
ENV VITE_API_BASE_URL=/api
RUN npm run build

# ---- web ----
FROM ${CADDY_IMAGE} AS web
COPY infra/docker/Caddyfile /etc/caddy/Caddyfile
COPY --from=frontend /frontend/dist /srv/site
