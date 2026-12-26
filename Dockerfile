# syntax=docker/dockerfile:1

# 1. Build the Expo web app.
FROM node:22-bookworm-slim AS web
WORKDIR /web
ENV CI=1 EXPO_NO_TELEMETRY=1
COPY mobile/package.json mobile/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY mobile/app.json mobile/tsconfig.json mobile/eslint.config.js ./
COPY mobile/src ./src
COPY mobile/assets ./assets
RUN npx expo export --platform web --output-dir dist

# 2. Serve the API and the web app from one Python service.
FROM python:3.11-slim AS app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    CARDLENS_WEB_DIR=/app/server/web
WORKDIR /app
RUN apt-get update \
    && apt-get install -y --no-install-recommends libglib2.0-0 libgomp1 libgl1 \
    && rm -rf /var/lib/apt/lists/*
COPY server/requirements.txt ./server/requirements.txt
RUN pip install --no-cache-dir -r server/requirements.txt
COPY server/app ./server/app
COPY server/demo_assets ./server/demo_assets
COPY server/seed/cardlens.sqlite3 ./server/data/cardlens.sqlite3
COPY --from=web /web/dist ./server/web
WORKDIR /app/server
EXPOSE 8790
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8790}"]
