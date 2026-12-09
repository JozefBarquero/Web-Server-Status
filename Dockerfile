FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

# Optional but recommended for temperature/SMART collectors.
RUN apt-get update \
    && apt-get install -y --no-install-recommends lm-sensors smartmontools \
    && rm -rf /var/lib/apt/lists/*

RUN groupadd --system server-monitor \
    && useradd --system --gid server-monitor --home /opt/server-monitor \
       --shell /usr/sbin/nologin server-monitor

WORKDIR /opt/server-monitor
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
RUN mkdir -p /var/log/server-monitor /var/lib/server-monitor \
    && chown -R server-monitor:server-monitor /var/log/server-monitor \
       /var/lib/server-monitor /opt/server-monitor

USER server-monitor

EXPOSE 54001

HEALTHCHECK --interval=5s --timeout=5s --start-period=3s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:54001/healthz', timeout=3)"

# Binding to 0.0.0.0 is intentional *inside the container only*: the host
# publishes it on 127.0.0.1 (see docker-compose.yml), never directly on the LAN.
# The explicit opt-in acknowledges that container-local plaintext HTTP is used.
# Create the first account once with:
#   docker compose exec server-monitor python monitor.py --init-admin admin
CMD ["python", "monitor.py", "--no-gui", "--bind", "0.0.0.0", "--i-know-what-im-doing"]
