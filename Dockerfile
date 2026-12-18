FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /service

# Install exact pinned runtime dependencies from universal lockfile in a cached layer
COPY requirements.lock ./
RUN pip install --upgrade pip \
    && pip install -r requirements.lock

COPY pyproject.toml README.md alembic.ini ./
COPY alembic ./alembic
COPY app ./app
RUN pip install --no-deps . \
    && useradd --create-home --shell /bin/bash appuser

USER appuser

EXPOSE 8000

# Apply Alembic migrations on startup, then run single-worker Uvicorn (in-memory WS broker).
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1"]
