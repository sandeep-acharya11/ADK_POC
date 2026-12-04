# syntax=docker/dockerfile:1
#
# One Dockerfile for every onboarded agent.
#
# Which agent gets built is a build argument, so onboarding never involves
# writing or copying a Dockerfile:
#
#   docker build -f agents/Dockerfile --build-arg AGENT_DIR=weather_agent \
#       -t <user>/adk-agent-weather:latest .
#
# The build context is the repository root, because the image needs both the
# agent's own folder and the shared `agentkit` package. The resulting image is
# standalone: it contains no part of the supervisor and is deployed on its own.

###############################################################################
# Stage 1 - build wheels for every dependency.
###############################################################################
FROM python:3.12-slim AS builder

ARG AGENT_DIR

ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /build

# Debian's default mirrors are plain HTTP. Networks that block outbound port 80
# make apt-get update fail silently, after which installs report "Unable to
# locate package". deb.debian.org serves the same content over HTTPS.
RUN sed -i 's|http://deb.debian.org|https://deb.debian.org|g' \
        /etc/apt/sources.list.d/debian.sources \
    && apt-get update \
    && apt-get install -y --no-install-recommends build-essential \
    && rm -rf /var/lib/apt/lists/*

# The shared base every agent needs, plus the agent's own extras if it has any.
COPY agents/requirements.txt ./requirements.txt
COPY agents/${AGENT_DIR}/ ./agent_src/
RUN cat ./agent_src/requirements.txt >> requirements.txt 2>/dev/null || true

RUN python -m pip install --upgrade pip \
    && pip wheel --wheel-dir /wheels -r requirements.txt

###############################################################################
# Stage 2 - the runtime image.
###############################################################################
FROM python:3.12-slim AS runtime

ARG AGENT_DIR

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    PORT=8080 \
    AGENT_MODULE=agent.agent

RUN sed -i 's|http://deb.debian.org|https://deb.debian.org|g' \
        /etc/apt/sources.list.d/debian.sources \
    && apt-get update \
    && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 appuser

WORKDIR /app

COPY --from=builder /wheels /wheels
COPY --from=builder /build/requirements.txt .
RUN pip install --no-index --find-links=/wheels -r requirements.txt \
    && rm -rf /wheels

# The agent always lands at /app/agent, whatever it is called in the repo, so
# AGENT_MODULE=agent.agent resolves for every agent without per-image tuning.
COPY agentkit ./agentkit
COPY agents/${AGENT_DIR}/ ./agent/

# Catch a missing or misspelled --build-arg AGENT_DIR at build time rather than
# as a confusing ImportError when the container starts.
RUN test -f /app/agent/agent.py \
    || (echo "Build arg AGENT_DIR must name a folder under agents/ that contains agent.py" >&2 && exit 1)

USER appuser

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD curl -fsS "http://127.0.0.1:${PORT}/healthz" || exit 1

CMD ["python", "-m", "agentkit"]
