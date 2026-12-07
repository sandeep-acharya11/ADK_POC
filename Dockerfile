# syntax=docker/dockerfile:1
#
# The SUPERVISOR image. It contains no agent code: agents are separate images
# built from agents/Dockerfile and deployed independently, and the supervisor
# finds them at runtime through their A2A cards.

###############################################################################
# Stage 1 - build wheels for every dependency.
# Keeping compilation here means the runtime image carries no build toolchain.
###############################################################################
FROM python:3.12-slim AS builder

ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /build

# Debian's default mirrors are plain HTTP. Networks that block outbound port 80
# make apt-get update fail silently, after which installs report "Unable to
# locate package". deb.debian.org serves the same content over HTTPS, and the
# base image already ships ca-certificates.
RUN sed -i 's|http://deb.debian.org|https://deb.debian.org|g' \
        /etc/apt/sources.list.d/debian.sources \
    && apt-get update \
    && apt-get install -y --no-install-recommends build-essential \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN python -m pip install --upgrade pip \
    && pip wheel --wheel-dir /wheels -r requirements.txt

###############################################################################
# Stage 2 - the runtime image.
###############################################################################
FROM python:3.12-slim AS runtime

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    PORT=8080 \
    APP_NAME=adk-supervisor

# curl is only here for the HEALTHCHECK below; drop both if you would rather
# rely solely on the Container App probes defined in Terraform.
RUN sed -i 's|http://deb.debian.org|https://deb.debian.org|g' \
        /etc/apt/sources.list.d/debian.sources \
    && apt-get update \
    && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 appuser

WORKDIR /app

COPY --from=builder /wheels /wheels
COPY requirements.txt .
RUN pip install --no-index --find-links=/wheels -r requirements.txt \
    && rm -rf /wheels

COPY app ./app

USER appuser

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD curl -fsS "http://127.0.0.1:${PORT}/healthz" || exit 1

# Single worker, and realistically a single replica.
#
# Two pieces of state live in this process: ADK's in-memory sessions, and the
# agent registry. SESSION_DB_URL moves the first out. The second has no such
# escape hatch here - a heartbeat lands on one replica, so with several
# replicas each would hold a different view of who is onboarded. Running one
# replica is the honest configuration for this POC; sharing the registry
# properly means putting it behind a database or splitting it into its own
# service. See the README.
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT} --workers 1 --proxy-headers --forwarded-allow-ips='*'"]
