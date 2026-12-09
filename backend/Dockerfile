# Lookout backend. Native linux/arm64 build in CI (no QEMU).
# Base pinned by digest (multi-arch index), same as LedgerCore.
FROM python:3.11-slim@sha256:7032841967d07aa3353905945dc186901c89b6b319c61425f4439f677a4a8a34

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

COPY requirements.txt ./
RUN pip install -r requirements.txt

# Application code only (tests and dev files stay out of the image).
COPY app ./app

# Non-root, numeric UID so Kubernetes can enforce runAsNonRoot.
USER 1000

EXPOSE 8000

# Behind Traefik: trust X-Forwarded-* so the client IP (login throttling) is right.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", \
     "--proxy-headers", "--forwarded-allow-ips", "*"]
