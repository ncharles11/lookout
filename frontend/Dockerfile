# Lookout dashboard: Next.js static export served by nginx, non-root.
# Native linux/arm64 build in CI. Bases pinned by digest (multi-arch indexes).

# ── Stage 1: build the static export (not shipped) ──────────────────────────
FROM node:24-alpine@sha256:c20202e30389495313c0525dea9595a486ff2b09dda6bdf40bf95706e2498a54 AS builder
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY . .
RUN npm run build

# ── Stage 2: serve it ────────────────────────────────────────────────────────
# Alpine + Alpine's own nginx rather than a prebuilt nginx image: upstream
# nginx images lag weeks behind Alpine security fixes (the Trivy gate failed
# on nginx-unprivileged 1.28/1.30), while `apk upgrade` at build time picks
# up every published fix. Fewer packages too (no curl, libxml2, libxslt).
FROM alpine:3.24@sha256:f59abe656b692d901e184be3445e084786602108599d2a51d229c0f5a48c71bf
RUN apk upgrade --no-cache \
 && apk add --no-cache nginx \
 && rm -rf /etc/nginx/http.d /usr/share/nginx/html
COPY nginx.conf /etc/nginx/nginx.conf
COPY --from=builder /app/out /usr/share/nginx/html
# Non-root, numeric UID (runAsNonRoot). Writes only to /tmp (pid, temp files),
# so the root filesystem can be read-only.
USER 101
EXPOSE 8080
CMD ["nginx", "-e", "/dev/stderr", "-g", "daemon off;"]
