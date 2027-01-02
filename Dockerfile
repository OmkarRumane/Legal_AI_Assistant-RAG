FROM python:3.12-slim

# Tesseract reads scanned PDF pages
RUN apt-get update \
    && apt-get install -y --no-install-recommends tesseract-ocr \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /usr/local/bin/uv

WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-cache

COPY apps apps
COPY .streamlit .streamlit

RUN useradd --create-home app && mkdir data && chown app:app data
USER app
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1
