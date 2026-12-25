FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

RUN groupadd --system --gid 1000 dotabot \
    && useradd --system --uid 1000 --gid dotabot --home-dir /app --shell /usr/sbin/nologin dotabot \
    && mkdir -p /app/data \
    && chown -R dotabot:dotabot /app

COPY pyproject.toml README.md ./
COPY config.py ./
COPY bot ./bot
COPY services ./services
COPY db ./db
COPY models ./models
COPY utils ./utils

RUN pip install --no-cache-dir . \
    && chown -R dotabot:dotabot /app

USER dotabot

VOLUME ["/app/data"]

CMD ["python", "-m", "bot.main"]
