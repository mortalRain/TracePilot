FROM python:3.12.12-slim-bookworm@sha256:2986c55feb36e6cae00fa1fefb454283e4b33f35e75ff8bdd123b134130be301 AS base

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 UV_PYTHON_DOWNLOADS=never
WORKDIR /app
RUN pip install --no-cache-dir uv==0.9.11
COPY pyproject.toml uv.lock ./
ENV PATH="/app/.venv/bin:$PATH" PYTHONPATH="/app/src"

FROM base AS dependencies
RUN uv sync --locked --no-editable

FROM dependencies AS acceptance
COPY src ./src
COPY migrations ./migrations
COPY alembic.ini ./
COPY tests ./tests
USER 10001:10001

FROM base AS runtime
RUN --mount=type=bind,from=dependencies,source=/root/.cache/uv,target=/root/.cache/uv,rw uv sync --locked --offline --no-dev --no-editable
COPY src ./src
COPY migrations ./migrations
COPY alembic.ini ./
USER 10001:10001
CMD ["uvicorn", "tracepilot.api.main:app", "--host", "0.0.0.0", "--port", "8080", "--no-access-log"]
