# syntax=docker/dockerfile:1

# ---------- Stage 1: builder (has uv; thrown away at the end) ----------
FROM python:3.13-slim AS builder

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=0

WORKDIR /app

# Dependencies first -> this layer is cached until pyproject.toml/uv.lock change
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

# Our code last (changes often)
COPY src/ ./src/
RUN uv sync --frozen --no-dev --no-editable

# ---------- Stage 2: runtime (small, no uv, not root) ----------
FROM python:3.13-slim AS runtime

RUN useradd --create-home --uid 10001 ledger

# The app runs from /app/.venv, so pip is never used at runtime. Removing it
# also removes pip's old private copies of urllib3/msgpack that Trivy flagged.
RUN python -m pip uninstall -y pip
WORKDIR /app
COPY --from=builder --chown=ledger:ledger /app/.venv /app/.venv
# Migrations ship inside the image, so the same image can run `alembic upgrade head`
COPY --chown=ledger:ledger alembic.ini ./
COPY --chown=ledger:ledger alembic/ ./alembic/

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

USER ledger
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/v1/health', timeout=2)"]

CMD ["uvicorn", "ledgerlite.api.main:app", "--host", "0.0.0.0", "--port", "8000"]