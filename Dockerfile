FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /service

# Install third-party dependencies in a cached layer independent of app/ code changes
COPY pyproject.toml README.md ./
RUN mkdir -p app \
    && touch app/__init__.py \
    && pip install --upgrade pip \
    && pip install . \
    && rm -rf app

COPY app ./app
RUN pip install --no-deps . \
    && useradd --create-home --shell /bin/bash appuser

USER appuser

EXPOSE 8000

# Single worker is intentional because AccountEventBroker holds WebSocket subscriptions in-memory.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
