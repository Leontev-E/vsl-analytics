FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    VSL_HOST=0.0.0.0 \
    VSL_PORT=18876 \
    VSL_CONFIG=/etc/vsl-analytics/config.json

WORKDIR /opt/vsl-analytics

COPY backend/ ./backend/
COPY web/ ./web/
COPY tools/ ./tools/
COPY include.php ./include.php

RUN groupadd -r vsl && useradd -r -g vsl -d /opt/vsl-analytics -s /sbin/nologin vsl \
    && mkdir -p /etc/vsl-analytics /var/lib/vsl-analytics \
    && chown -R vsl:vsl /opt/vsl-analytics /etc/vsl-analytics /var/lib/vsl-analytics

USER vsl
EXPOSE 18876

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:18876/health', timeout=3)" || exit 1

CMD ["python3", "backend/server.py"]
