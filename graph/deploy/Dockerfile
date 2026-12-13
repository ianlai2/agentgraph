# Build from graph/:  docker build -f deploy/Dockerfile .
ARG BASE=python:3.12-slim
FROM ${BASE}

# HOST=0.0.0.0 so a published port reaches the console; `serve` refuses it without MONITOR_TOKEN (24+ chars).
ENV PYTHONUNBUFFERED=1 \
    HOST=0.0.0.0 \
    PORT=8080 \
    AGENTGRAPH_DB=/data/agentgraph.db

WORKDIR /app
COPY pyproject.toml ./
COPY agentgraph ./agentgraph
RUN pip install --no-cache-dir .

# Runs as root so it can write to a Fly volume, which is mounted root-owned.
VOLUME /data
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request,os;urllib.request.urlopen(f'http://127.0.0.1:{os.environ[\"PORT\"]}/healthz',timeout=4)"
CMD ["python", "-m", "agentgraph.serve"]
