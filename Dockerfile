# ╔══════════════════════════════════════════════════════════╗
# ║  RepoLens – Multi-stage Dockerfile                      ║
# ╚══════════════════════════════════════════════════════════╝

FROM node:20-slim AS web-builder

WORKDIR /web
COPY web/package.json ./
RUN npm install --no-audit --no-fund
COPY web/ ./
RUN npm run build

FROM python:3.12-slim AS base

# Prevent Python from buffering stdout/stderr
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

# Install system deps (git is required for GitPython cloning)
RUN apt-get update && apt-get install -y --no-install-recommends \
    git \
    build-essential \
    libpq-dev \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# ── Install Python dependencies ─────────────────────────
COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -r requirements.txt

# ── Create non-root user and directories ────────────────
RUN useradd -m appuser \
    && mkdir -p /tmp/codequery_repos \
    && chown -R appuser:appuser /app /tmp/codequery_repos

# ── Copy application code ───────────────────────────────
ARG REPOLENS_RELEASE=20260806_1
LABEL org.opencontainers.image.revision=$REPOLENS_RELEASE
COPY --chown=appuser:appuser . .
COPY --from=web-builder --chown=appuser:appuser /web/dist /app/web/dist

USER appuser

# ── Default command: run the API server ──────────────────
EXPOSE 8080
CMD ["sh", "-c", "alembic upgrade head && python scripts/seed_repos.py && exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8080}"]
