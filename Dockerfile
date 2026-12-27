# icloud-for-agents remote MCP server for a Linux host / VPS.
# Mail and Calendar work here; Reminders and Notes need the macOS backend
# (they return a clear "needs the macOS backend" error in this image).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    ICLOUD_FOR_AGENTS_HOME=/data \
    MCP_HTTP_HOST=0.0.0.0 \
    MCP_HTTP_PORT=8765 \
    MCP_ALLOW_REMOTE_BIND=1 \
    PYTHONPATH=/app

RUN groupadd --system --gid 10001 app \
 && useradd --system --uid 10001 --gid app --home-dir /data --shell /usr/sbin/nologin app \
 && mkdir -p /data /app \
 && chown app:app /data && chmod 700 /data

# Stdlib only: no pip install, no build step, nothing downloaded.
WORKDIR /app
COPY LICENSE ./
COPY icloud_for_agents ./icloud_for_agents

USER app
VOLUME ["/data"]
EXPOSE 8765

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8765/healthz', timeout=3).status == 200 else 1)"

# Plain HTTP inside the container. Publish it only to localhost or to a
# tunnel / reverse proxy that terminates HTTPS - never directly to the internet.
CMD ["python", "-m", "icloud_for_agents", "serve", "--http", "--host", "0.0.0.0", "--allow-remote-bind"]
