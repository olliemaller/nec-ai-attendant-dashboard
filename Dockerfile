# nec-ai-attendant-dashboard
#   docker build -t nec-ai-attendant-dashboard .
#   docker run -d --name attendant-dashboard -p 192.0.2.20:8098:8098 \
#     -v /srv/attendant-dashboard/dashboard.toml:/etc/nec-ai-attendant-dashboard/dashboard.toml:ro \
#     -v attendant-dashboard-data:/data \
#     nec-ai-attendant-dashboard
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    DASHBOARD_BIND=0.0.0.0 \
    DASHBOARD_PORT=8098 \
    DASHBOARD_DATA_DIR=/data

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY dashboard ./dashboard
RUN useradd --system --uid 10001 --home-dir /app --shell /usr/sbin/nologin dashboard \
    && mkdir /data && chown dashboard /data
USER dashboard
# Contacts live here: mount a volume to keep them.
VOLUME /data

EXPOSE 8098
HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
  CMD ["python", "-c", "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"DASHBOARD_PORT\", \"8098\")}/healthz', timeout=2)"]

CMD ["python", "-m", "dashboard"]
