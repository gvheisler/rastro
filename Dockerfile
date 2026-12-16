# syntax=docker/dockerfile:1

FROM python:3.12-slim AS builder
COPY --from=ghcr.io/astral-sh/uv:0.10.9 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_NO_DEV=1 \
    UV_PYTHON_DOWNLOADS=0
WORKDIR /app

# Dependencies first: this layer only changes with the lockfile.
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-install-project

# README and LICENSE are part of the package metadata. The install stays editable, so
# rastro.config.ROOT resolves to /app, next to sql/ and models.toml.
COPY README.md LICENSE ./
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked


FROM python:3.12-slim
RUN useradd --uid 10001 --create-home --shell /usr/sbin/nologin rastro
WORKDIR /app

# Code belongs to root: the app user can read it but not change it.
COPY --from=builder /app ./
COPY sql ./sql
COPY models.toml ./
COPY .streamlit ./.streamlit
# The app reads its colours and logos from the brand folder.
COPY docs/brand ./docs/brand
# Only for an ingest on the server (docs/deploy.md).
COPY scripts/download_federal.py ./scripts/
RUN install -d -o rastro -g rastro data data/raw logs

ENV PATH=/app/.venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    STREAMLIT_SERVER_ADDRESS=0.0.0.0 \
    STREAMLIT_SERVER_PORT=8501 \
    STREAMLIT_SERVER_HEADLESS=true \
    STREAMLIT_SERVER_FILE_WATCHER_TYPE=none

USER rastro
EXPOSE 8501
HEALTHCHECK --interval=15s --timeout=5s --start-period=30s --retries=4 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8501/_stcore/health', timeout=4)"]
CMD ["streamlit", "run", "src/rastro/app/streamlit_app.py"]
