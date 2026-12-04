# ============================================================
# Dockerfile — one image for both programs
#
#   testbed : python -m testbed.launch  (8 storage endpoints, 7 authorities,
#             issuer, node — all as processes inside one container, because
#             public.json addresses every party at 127.0.0.1)
#   client  : python client_app.py      (shares the testbed's network)
#
# Build args:
#   INSTALL_KUBO=true   also install the ipfs program, so the testbed starts
#                       the local Kubo node (endpoint "kubo-local")
# ============================================================

FROM python:3.12-slim

ARG INSTALL_KUBO=false
ARG KUBO_VERSION=v0.32.1
ARG TARGETARCH=amd64

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONIOENCODING=utf-8 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Optional: the ipfs program for the local Kubo node.
RUN if [ "$INSTALL_KUBO" = "true" ]; then \
        apt-get update && apt-get install -y --no-install-recommends curl ca-certificates \
        && curl -fsSL "https://dist.ipfs.tech/kubo/${KUBO_VERSION}/kubo_${KUBO_VERSION}_linux-${TARGETARCH}.tar.gz" \
           | tar -xz -C /tmp \
        && install -m 0755 /tmp/kubo/ipfs /usr/local/bin/ipfs \
        && rm -rf /tmp/kubo \
        && apt-get purge -y curl && apt-get autoremove -y && rm -rf /var/lib/apt/lists/*; \
    fi

# Dependencies first, so code changes do not reinstall them.
# ursa-bbs-signatures ships a native library that is not built for every
# platform (e.g. arm64). If it fails, the code falls back to ECDSA credentials.
COPY requirements.txt .
RUN grep -v -i '^ursa-bbs-signatures' requirements.txt > /tmp/req.txt \
    && pip install -r /tmp/req.txt \
    && (pip install "ursa-bbs-signatures>=1.0.1" \
        || echo "[BUILD] ursa-bbs-signatures unavailable on this platform: ECDSA fallback will be used")

COPY . .

# Non-root user; the state folders become named volumes and inherit this ownership.
RUN useradd --create-home --uid 1000 app \
    && mkdir -p /app/testbed_data /app/node_data /app/client_data \
    && chown -R app:app /app
USER app

# Generated state lives in volumes (see docker-compose.yml).
ENV TESTBED_DIR=/app/testbed_data \
    NODE_DATA_DIR=/app/node_data \
    CLIENT_DATA_DIR=/app/client_data \
    NODE_DB=/app/node_data/thesis_blockchain.db \
    KUBO_BIN= \
    FLASK_HOST=0.0.0.0 \
    FLASK_PORT=5000

EXPOSE 5000 5050

# testbed.launch stops its child processes cleanly on Ctrl+C (SIGINT).
STOPSIGNAL SIGINT

HEALTHCHECK --interval=10s --timeout=5s --start-period=60s --retries=5 \
    CMD python -c "import requests,sys; sys.exit(0 if requests.get('http://127.0.0.1:5000/api/health', timeout=3).ok else 1)"

CMD ["python", "-m", "testbed.launch"]
