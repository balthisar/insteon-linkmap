# syntax=docker/dockerfile:1

FROM python:3.12-slim-bookworm AS build

ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /build
RUN python -m pip install --no-cache-dir uv==0.13.8

COPY pyproject.toml uv.lock README.md LICENSE ./
COPY src ./src
RUN uv build --wheel --out-dir /dist \
    && uv export --frozen --no-dev --no-emit-project \
        --output-file /dist/requirements.txt


FROM python:3.12-slim-bookworm AS runtime

ARG VERSION=dev

LABEL org.opencontainers.image.title="insteon-linkmap" \
      org.opencontainers.image.description="Web map and live state for insteon-mqtt" \
      org.opencontainers.image.source="https://github.com/balthisar/insteon-linkmap" \
      org.opencontainers.image.url="https://github.com/balthisar/insteon-linkmap" \
      org.opencontainers.image.licenses="CC0-1.0" \
      org.opencontainers.image.version="${VERSION}"

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 1000 linkmap \
    && useradd --uid 1000 --gid linkmap --no-create-home \
        --home-dir /app --shell /usr/sbin/nologin linkmap \
    && mkdir -p /app \
    && chown linkmap:linkmap /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    CONFIG_ROOT=/config \
    HOST=0.0.0.0 \
    PORT=8080 \
    LOG_LEVEL=info

COPY --from=build /dist/*.whl /dist/requirements.txt /tmp/wheels/
RUN python -m pip install --no-cache-dir -r /tmp/wheels/requirements.txt \
    && python -m pip install --no-cache-dir --no-deps /tmp/wheels/*.whl \
    && rm -rf /tmp/wheels

WORKDIR /app
USER linkmap

EXPOSE 8080
STOPSIGNAL SIGTERM

HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
    CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/healthz' % os.environ.get('PORT', '8080'), timeout=3)"

ENTRYPOINT ["insteon-linkmap"]
