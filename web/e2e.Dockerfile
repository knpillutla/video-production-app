FROM node:22-bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends chromium fonts-dejavu-core && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY web/package*.json ./
RUN npm ci
COPY web/playwright.config.ts ./
COPY web/e2e ./e2e
ENV CHROMIUM_PATH=/usr/bin/chromium
CMD ["node", "e2e/run.mjs"]

