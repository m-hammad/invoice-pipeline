# One image for every Python service (web, worker, erp, migrate, tools).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_HTTP_TIMEOUT=300 \
    PATH="/opt/venv/bin:$PATH"

# Tesseract OCR (English) for confidence signals and the local-model extractor.
RUN apt-get update \
    && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:0.13.8 /uv /uvx /bin/

WORKDIR /app
# Dependencies first (cached unless one of these two files changes), then the code.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY README.md alembic.ini ./
COPY migrations ./migrations
COPY config ./config
COPY prompts ./prompts
COPY invoices ./invoices
RUN uv sync --frozen --no-dev

RUN useradd --uid 10001 --create-home app \
    && mkdir -p /app/data/uploads /app/reports /run/secrets \
    && chown -R app /app/data /run/secrets
USER app

CMD ["invoices", "--help"]
