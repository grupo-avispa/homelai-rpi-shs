# HomeLAI assistant: MQTT audio -> Vosk (STT) -> DIET (NLU) -> Home Assistant
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1

WORKDIR /app

# libvosk.so (aarch64) needs libatomic, which python:3.12-slim does not include
RUN apt-get update \
    && apt-get install -y --no-install-recommends libatomic1 \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir uv

# Dependencies first (cached layer); the package must be at /app/src so that
# Config finds /app/config and /app/models
COPY pyproject.toml uv.lock README.md ./
COPY src ./src
RUN uv sync --frozen --no-dev

COPY scripts ./scripts
COPY config ./config

# Vosk models are not part of the image: mount them at /app/models (see docker-compose.yml)
VOLUME ["/app/models"]

CMD ["/app/.venv/bin/python", "scripts/run.py"]
