# Pull the official GitHub MCP server binary out of GitHub's published
# image so it can run over stdio with no Docker daemon at runtime, which
# is what Cloud Run needs (see app/agents/github_mcp.py).
FROM ghcr.io/github/github-mcp-server AS ghmcp

FROM python:3.12-slim

# git is needed by orchestrator.clone_repo to fetch the target repo.
RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghmcp /server/github-mcp-server /usr/local/bin/github-mcp-server

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Runtime deps of the demo target repo, so the sandbox can import its
# modules. torch from the CPU-only wheel index to keep the image sane.
COPY sandbox-requirements.txt .
RUN pip install --no-cache-dir \
    --index-url https://download.pytorch.org/whl/cpu \
    --extra-index-url https://pypi.org/simple \
    -r sandbox-requirements.txt

COPY app/ ./app/

ENV PORT=8080

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080"]
