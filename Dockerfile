# HomeLAI Vosk. Two targets:
#   wyoming (default)  the Wyoming speech-to-text server, port 10300
#   mqtt               the MQTT example: MQTT audio -> Vosk -> DIET -> Home Assistant
#
#   docker build -t homelai/vosk-wyoming .
#   docker build --target mqtt -t homelai/assistant .
FROM python:3.12-slim AS base

ENV PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1

WORKDIR /app

# libvosk.so (aarch64) needs libatomic, which python:3.12-slim does not include
RUN apt-get update \
    && apt-get install -y --no-install-recommends libatomic1 \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir uv

# The package must be at /app/src so that the defaults find /app/config and /app/models
COPY pyproject.toml uv.lock README.md ./
COPY src ./src

# Vosk models are not part of the image: mount them at /app/models (models/vosk/vosk-model-*-<lang>-*)
VOLUME ["/app/models"]


FROM base AS mqtt
RUN uv sync --frozen --no-dev --extra mqtt
COPY config ./config
COPY examples/mqtt ./examples/mqtt
CMD ["/app/.venv/bin/python", "examples/mqtt/run.py"]


FROM base AS wyoming
RUN uv sync --frozen --no-dev
COPY config ./config
EXPOSE 10300
# Arguments go to the server: see `homelai-wyoming-vosk --help`
ENTRYPOINT ["/app/.venv/bin/homelai-wyoming-vosk"]
