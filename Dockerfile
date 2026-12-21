# The base image by digest, so every build starts from the same bytes; Dependabot moves the digest (docker
# ecosystem, after its 14-day cooldown) when python:3.14-slim is rebuilt.
FROM python:3.14-slim@sha256:22eafb370920ad8b429e0aec3fff433e0669968519f5d60469d83729c138b28b
WORKDIR /app
COPY pyproject.toml requirements-tested.txt README.md LICENSE ./
COPY jev_router ./jev_router
RUN pip install --no-cache-dir . -c requirements-tested.txt && useradd --uid 10001 --create-home router
USER 10001
ENV ROUTER_MODE=demo TYPESAFE_LOG_LEVEL=off ROUTER_HOST=0.0.0.0
EXPOSE 8100
# Python, since the slim image has no curl. A container that is up and not yet ready is not unhealthy.
# It asks the port the router listens on, which ROUTER_PORT may move.
HEALTHCHECK --interval=30s --timeout=3s --start-period=10s \
  CMD ["python", "-c", "import os, urllib.request; urllib.request.urlopen(f\"http://127.0.0.1:{os.environ.get('ROUTER_PORT', '').strip() or 8100}/healthz\", timeout=2)"]
CMD ["python", "-m", "jev_router"]
