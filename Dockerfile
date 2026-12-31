# Daily sync job. `docker run --rm -e API_KEY=... <image>` runs once and exits
# 0 on success, 1 if any article failed to sync.
FROM python:3.12-slim-bookworm

COPY --from=ghcr.io/astral-sh/uv:0.14 /uv /usr/local/bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Dependencies first, so this layer is cached until pyproject.toml / uv.lock change.
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project

COPY src ./src
COPY main.py ./
RUN uv sync --frozen --no-dev --no-editable

# Optional: `docker build --build-arg GIT_SHA=$(git rev-parse --short HEAD)`
ARG GIT_SHA=""
ENV GIT_SHA=$GIT_SHA

RUN useradd --create-home --uid 10001 app && chown app /app
USER app

ENTRYPOINT ["python", "main.py"]
