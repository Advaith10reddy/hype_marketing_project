# PourCast API — container image for Cloud Run.
# The same image serves HTTP traffic, runs `alembic upgrade head` as a migration job, and runs the seed
# job; only the command differs. One artifact, one thing to promote between environments.

FROM python:3.12-slim AS base

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    # Outside /app so `docker compose` can bind-mount the source over it for hot reload.
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH="/opt/venv/bin:$PATH"

COPY --from=ghcr.io/astral-sh/uv:0.12.1 /uv /uvx /bin/

WORKDIR /app

# Dependencies first: this layer only rebuilds when the lockfile changes. The application itself is not
# installed as a package — it is imported from the working directory.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY alembic.ini ./
COPY app ./app

# Cloud Run injects PORT; 8080 is the default it uses.
ENV PORT=8080
EXPOSE 8080

RUN useradd --create-home --uid 10001 appuser && chown -R appuser:appuser /app
USER appuser

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request,os;urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\",\"8080\")}/healthz').read()"

# Gunicorn supervises uvicorn workers: worker restarts on crash, graceful shutdown on SIGTERM.
CMD ["sh", "-c", "exec gunicorn app.main:app --worker-class uvicorn_worker.UvicornWorker --bind 0.0.0.0:${PORT:-8080} --workers ${WEB_CONCURRENCY:-2} --timeout 120 --graceful-timeout 30 --access-logfile - --error-logfile -"]
