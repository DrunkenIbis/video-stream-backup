FROM docker.io/library/python:3.12-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PLAYWRIGHT_BROWSERS_PATH=/opt/playwright \
    PLAYWRIGHT_SKIP_BROWSER_GC=1 \
    HOME=/tmp

WORKDIR /app
COPY requirements.txt ./
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg ca-certificates libatomic1 \
    && pip install --requirement requirements.txt \
    && python -m playwright install --with-deps chromium \
    && chmod -R a+rX /opt/playwright \
    && rm -rf /var/lib/apt/lists/*
RUN groupadd --gid 1000 tvbackup \
    && useradd --uid 1000 --gid 1000 --no-create-home tvbackup \
    && mkdir -p /config /downloads /auth \
    && chown 1000:1000 /config /downloads

COPY drtv_backup.py media_backup.py artwork.py episode_files.py episode_status.py subscriptions.py subscription_service.py ./
USER 1000:1000
STOPSIGNAL SIGTERM
ENTRYPOINT ["python", "subscription_service.py", "--db", "/config/subscriptions.sqlite3"]
CMD ["serve"]
