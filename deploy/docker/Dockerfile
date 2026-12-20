# Argus on a server, with its browsers: the web app, the Browser API (/bip/v1) and the MCP server (/mcp) on one port.
#
#   docker compose -f deploy/docker/compose.yaml up -d --build
#
# Argus listens inside the container only; Caddy (compose.yaml) is the front door with HTTPS. See docs/BROWSER_API.md.
FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    ARGUS_DATA_DIR=/data ARGUS_KEY_BACKEND=file \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright

WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends libatomic1 && rm -rf /var/lib/apt/lists/*
COPY pyproject.toml README.md LICENSE NOTICE ./
COPY argus ./argus
RUN pip install --no-cache-dir . \
 && python -m playwright install --with-deps chromium \
 && chmod -R a+rX /ms-playwright \
 && useradd --uid 10001 --create-home --shell /usr/sbin/nologin argus \
 && mkdir -p /data && chown argus:argus /data

USER 10001
VOLUME ["/data"]
EXPOSE 7860
# The browser needs shared memory: compose.yaml sets shm_size. Sessions run headless.
CMD ["sh", "-c", "exec argus-web --no-browser --host 0.0.0.0 --port 7860 --public-url \"$ARGUS_PUBLIC_URL\""]
