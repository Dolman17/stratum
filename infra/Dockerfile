# syntax=docker/dockerfile:1
# Stratum images: api (also migrate, scheduler and CPU worker), transcribe (GPU queue), transcribe-cuda, converter and web.
ARG UBUNTU=ubuntu:24.04
ARG NODE=node:22-bookworm-slim
ARG CADDY=caddy:2-alpine

FROM ${UBUNTU} AS system
ENV DEBIAN_FRONTEND=noninteractive LANG=C.UTF-8 PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PATH=/app/.venv/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin
RUN apt-get update && apt-get install -y --no-install-recommends python3.12 python3.12-venv ca-certificates tzdata && rm -rf /var/lib/apt/lists/*
WORKDIR /app
# Files on volumes belong to the person who runs setup, so no container needs root.
ARG UID=1000
ARG GID=1000
RUN if id ubuntu >/dev/null 2>&1; then userdel -r ubuntu 2>/dev/null; fi; groupadd -o -g ${GID} stratum && useradd -o -u ${UID} -g stratum -d /tmp -s /usr/sbin/nologin stratum \
 && install -d -o stratum -g stratum /var/lib/stratum /var/backups/stratum /var/lib/whisper

FROM system AS build
ARG UV=0.11.32
RUN python3.12 -m venv /opt/uv && /opt/uv/bin/pip install --no-cache-dir --quiet uv==${UV} && ln -s /opt/uv/bin/uv /usr/local/bin/uv
ENV UV_LINK_MODE=copy UV_PYTHON=/usr/bin/python3.12 UV_COMPILE_BYTECODE=1 UV_NO_CACHE=1
COPY pyproject.toml uv.lock ./
COPY services/api/pyproject.toml services/api/README.md services/api/
COPY services/worker/pyproject.toml services/worker/
RUN uv sync --frozen --no-dev --all-packages --no-install-workspace
COPY services services
RUN uv sync --frozen --no-dev --all-packages --no-editable

FROM build AS build-transcribe
RUN uv sync --frozen --no-dev --all-packages --no-editable --extra transcription

# --- Python services ---
FROM system AS api
RUN apt-get update && apt-get install -y --no-install-recommends postgresql-client-16 ffmpeg && rm -rf /var/lib/apt/lists/*
COPY --from=build /app/.venv /app/.venv
COPY services/api/migrations /app/migrations
ENV STRATUM_MIGRATIONS=/app/migrations
USER stratum
CMD ["uvicorn", "stratum.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*", "--no-server-header", "--log-level", "warning"]

FROM api AS transcribe
COPY --from=build-transcribe /app/.venv /app/.venv

# CUDA 12 and cuDNN 9 are the last releases that support the GTX 1080 (Pascal). Do not move these to CUDA 13.
FROM build-transcribe AS build-cuda
RUN uv pip install --python /app/.venv/bin/python "nvidia-cublas-cu12==12.9.*" "nvidia-cudnn-cu12==9.10.*"

FROM api AS transcribe-cuda
COPY --from=build-cuda /app/.venv /app/.venv
ENV LD_LIBRARY_PATH=/app/.venv/lib/python3.12/site-packages/nvidia/cublas/lib:/app/.venv/lib/python3.12/site-packages/nvidia/cudnn/lib

# Opens untrusted files. It has no database, keys or network route out.
FROM system AS converter
RUN apt-get update && apt-get install -y --no-install-recommends libreoffice-writer-nogui libreoffice-calc-nogui fonts-liberation fonts-dejavu-core tesseract-ocr tesseract-ocr-eng && rm -rf /var/lib/apt/lists/*
COPY --from=build /app/.venv /app/.venv
USER stratum
CMD ["uvicorn", "stratum.converter.app:app", "--host", "0.0.0.0", "--port", "8100", "--log-level", "warning"]

# --- Web ---
FROM ${NODE} AS web-build
WORKDIR /src
COPY package.json package-lock.json ./
COPY apps/web/package.json apps/web/
COPY apps/desktop/package.json apps/desktop/
COPY packages/contracts/package.json packages/contracts/
RUN npm ci --ignore-scripts --no-audit --no-fund
COPY packages packages
COPY apps/web apps/web
RUN npm run build --workspace @stratum/web

FROM ${CADDY} AS web
COPY infra/caddy/Caddyfile /etc/caddy/Caddyfile
COPY --from=web-build /src/apps/web/dist /srv
# The packaged binary may bind low ports, which a container without privileges cannot run.
RUN cp /usr/bin/caddy /usr/bin/caddy-plain && mv /usr/bin/caddy-plain /usr/bin/caddy
USER 1000:1000
