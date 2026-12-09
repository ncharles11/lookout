# Lookout dashboard: Next.js static export served by unprivileged nginx.
# Bases pinned by digest (multi-arch indexes). Native linux/arm64 build in CI.

# ── Stage 1: build the static export ─────────────────────────────────────────
FROM node:24-alpine@sha256:c20202e30389495313c0525dea9595a486ff2b09dda6bdf40bf95706e2498a54 AS builder
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY . .
RUN npm run build

# ── Stage 2: serve it (nginx as UID 101, port 8080, no root) ─────────────────
FROM nginxinc/nginx-unprivileged:1.28-alpine@sha256:7377697a821c131a924a7105fafbe7414db4e9fcc77a6f08f776f33f141ec3f8
COPY --from=builder /app/out /usr/share/nginx/html
COPY nginx.conf /etc/nginx/conf.d/default.conf
EXPOSE 8080
