FROM node:24-bookworm-slim AS node

FROM node AS frontend-build
WORKDIR /build/frontend
ENV NEXT_TELEMETRY_DISABLED=1
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim-bookworm AS runtime
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    NEXT_TELEMETRY_DISABLED=1 \
    NODE_ENV=production \
    PORT=8080 \
    DATABASE_URL=sqlite:////data/icompass.db \
    CATALOG_DATABASE_URL=sqlite:////data/icompass-catalog.sqlite \
    QS_RANKINGS_DB=/data/qs_rankings.sqlite \
    CATALOG_AUTO_REFRESH=0 \
    ICOMPASS_EXECUTION_MODE=queue \
    ICOMPASS_RESEARCH_ENGINE=harness \
    ICOMPASS_RESEARCH_TRANSPORT=mcp \
    COOKIE_SECURE=1 \
    PLAYWRIGHT_BROWSERS_PATH=/opt/playwright
RUN apt-get update && apt-get install -y --no-install-recommends nginx ca-certificates \
    && rm -rf /var/lib/apt/lists/*
COPY --from=node /usr/local/bin/node /usr/local/bin/node
WORKDIR /app/backend
COPY backend/requirements.lock ./
RUN pip install --no-cache-dir -r requirements.lock \
    && python -m playwright install --with-deps chromium \
    && rm -rf /var/lib/apt/lists/*
COPY backend/app ./app
COPY --from=frontend-build /build/frontend/.next/standalone /app/frontend
COPY --from=frontend-build /build/frontend/.next/static /app/frontend/.next/static
COPY --from=frontend-build /build/frontend/public /app/frontend/public
COPY deploy /app/deploy
EXPOSE 8080
STOPSIGNAL SIGTERM
HEALTHCHECK --interval=30s --timeout=5s --start-period=90s --retries=3 \
    CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:' + os.getenv('PORT', '8080') + '/healthz', timeout=4)"
CMD ["python", "/app/deploy/start.py"]
