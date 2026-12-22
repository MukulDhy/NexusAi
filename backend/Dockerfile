# NexusAI API / worker image
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.11.21 /uv /usr/local/bin/uv

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    UV_NO_CACHE=1 UV_PYTHON_DOWNLOADS=never UV_COMPILE_BYTECODE=1 \
    PATH=/app/.venv/bin:$PATH
WORKDIR /app

# Dependencies come from the lockfile; this layer is rebuilt only when it changes.
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev

COPY alembic.ini ./
COPY alembic ./alembic
COPY app ./app
COPY config ./config
COPY docker-entrypoint.sh ./
RUN useradd --create-home --uid 10001 nexus && mkdir -p /app/storage && chown -R nexus /app/storage && chmod +x docker-entrypoint.sh
USER nexus

ENV NEXUS_STORAGE_DIR=/app/storage
EXPOSE 8000
ENTRYPOINT ["./docker-entrypoint.sh"]
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]
