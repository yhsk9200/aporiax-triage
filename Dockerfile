# syntax=docker/dockerfile:1

# Stage 1: Build React 19 + TypeScript + Tailwind CSS v4 static SPA
FROM --platform=$BUILDPLATFORM node:22-alpine AS frontend-builder

WORKDIR /build/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# Stage 2: Stateless linux/arm64 FastAPI runtime (non-root uid 10001)
FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    BAKED_DB_PATH=/app/baked/triage_seed.sqlite \
    RUNTIME_DB_PATH=/tmp/triage_runtime.sqlite

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt \
    && groupadd --gid 10001 appuser \
    && useradd --uid 10001 --gid 10001 --create-home --shell /usr/sbin/nologin appuser

COPY backend/ /app/backend/
COPY bake/ /app/bake/
COPY eval/golden_dataset.json /app/eval/golden_dataset.json
COPY baked/triage_seed.sqlite /app/baked/triage_seed.sqlite
COPY --from=frontend-builder /build/frontend/dist /app/frontend/dist

RUN chown -R 10001:10001 /app \
    && python -c "import sqlite3; c=sqlite3.connect('/app/baked/triage_seed.sqlite'); assert c.execute('SELECT COUNT(*) FROM incidents').fetchone()[0] == 7; assert c.execute('SELECT COUNT(*) FROM runbook_chunks WHERE embedding_ollama_json IS NOT NULL').fetchone()[0] >= 1; assert c.execute('SELECT COUNT(*) FROM runbook_chunks WHERE embedding_gemini_json IS NOT NULL').fetchone()[0] >= 1"

USER 10001:10001

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=2)"

CMD ["uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8000"]
