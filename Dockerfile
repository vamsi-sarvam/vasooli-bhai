FROM python:3.11-slim AS base

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential curl ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Dependency layer
COPY pyproject.toml README.md ./
RUN pip install --upgrade pip hatchling \
    && pip install .

# App source
COPY src ./src
COPY scripts ./scripts

RUN useradd -u 10001 -m copilot && mkdir -p /app/var && chown -R copilot:copilot /app
USER copilot

EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD curl -fsS http://localhost:8080/health || exit 1

CMD ["uvicorn", "copilot.main:app", "--host", "0.0.0.0", "--port", "8080"]
