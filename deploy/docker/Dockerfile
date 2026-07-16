# syntax=docker/dockerfile:1.7

FROM python:3.12-slim-bookworm AS python-base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/app/.venv

WORKDIR /app

COPY --from=ghcr.io/astral-sh/uv:0.11.28 /uv /usr/local/bin/uv
COPY --from=ghcr.io/astral-sh/uv:0.11.28 /uvx /usr/local/bin/uvx

FROM python-base AS builder

COPY pyproject.toml uv.lock AGENTS.md alembic.ini ./
COPY apps ./apps
COPY src ./src
COPY alembic ./alembic

RUN uv sync --frozen --no-dev --no-editable

FROM node:22.17.1-bookworm-slim AS operator-web-builder

WORKDIR /frontend/operator_web

COPY operator_web/package.json operator_web/package-lock.json ./

RUN npm ci

COPY operator_web ./

RUN npm run build

FROM python-base AS runtime-base

RUN groupadd --gid 10001 app && useradd --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin app

COPY --from=builder /app /app
COPY deploy/docker/entrypoints /entrypoints

RUN chmod 0555 /entrypoints/*.sh \
    && mkdir -p /var/lib/personal-ai-os/artifacts /var/lib/personal-ai-os/tmp \
    && chown -R 10001:10001 /var/lib/personal-ai-os

USER 10001:10001
WORKDIR /app

FROM runtime-base AS core-api

COPY --from=operator-web-builder /frontend/operator_web/dist /app/operator_web/dist

CMD ["/entrypoints/core-api.sh"]

FROM runtime-base AS maintenance-agent

CMD ["/entrypoints/maintenance-agent.sh"]

FROM runtime-base AS migration-job

CMD ["/entrypoints/migrate.sh"]

FROM python:3.12-slim-bookworm AS python-safe-offline-sandbox

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN groupadd --gid 65532 sandbox \
    && useradd --uid 65532 --gid 65532 --no-create-home --shell /usr/sbin/nologin sandbox

USER 65532:65532
WORKDIR /job

ENTRYPOINT ["python3"]
