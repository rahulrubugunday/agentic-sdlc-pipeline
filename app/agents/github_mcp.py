"""Context Agent's GitHub MCP toolset.

Context Agent talks to GitHub through the official github-mcp-server over
stdio (the deploy step uses direct API calls, see app/pipeline/deployer.py).
Transport is picked at build time:

1. If a `github-mcp-server` binary is on PATH, run it directly. This is
   the Cloud Run path: the Dockerfile copies the binary out of GitHub's
   published image, so no Docker daemon is needed at runtime.
2. Otherwise fall back to `docker run ghcr.io/github/github-mcp-server`.
   This is the local-dev path, unchanged from before, so a fresh clone
   with Docker running still works with no extra install.

PAT resolution order:
1. GITHUB_PERSONAL_ACCESS_TOKEN env var (how Cloud Run provides it).
2. The GITHUB_PERSONAL_ACCESS_TOKEN line in .github-mcp.env (how local
   dev provides it, matching orchestrator.clone_repo).
"""

import os
import shutil
import subprocess

from google.adk.tools.mcp_tool import McpToolset, StdioConnectionParams
from mcp import StdioServerParameters

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
GITHUB_MCP_ENV_FILE = os.path.join(REPO_ROOT, ".github-mcp.env")
GITHUB_MCP_IMAGE = "ghcr.io/github/github-mcp-server"


def load_github_pat() -> str:
    pat = os.environ.get("GITHUB_PERSONAL_ACCESS_TOKEN")
    if pat:
        return pat.strip()
    try:
        with open(GITHUB_MCP_ENV_FILE) as f:
            for line in f:
                if line.startswith("GITHUB_PERSONAL_ACCESS_TOKEN="):
                    return line.split("=", 1)[1].strip()
    except FileNotFoundError:
        pass
    raise RuntimeError(
        "GITHUB_PERSONAL_ACCESS_TOKEN not set and not found in .github-mcp.env"
    )


def _server_params() -> StdioServerParameters:
    pat = load_github_pat()
    binary = shutil.which("github-mcp-server")
    if binary:
        return StdioServerParameters(
            command=binary,
            args=["stdio"],
            env={**os.environ, "GITHUB_PERSONAL_ACCESS_TOKEN": pat},
        )
    if shutil.which("docker"):
        return StdioServerParameters(
            command="docker",
            args=[
                "run", "-i", "--rm",
                "-e", "GITHUB_PERSONAL_ACCESS_TOKEN",
                GITHUB_MCP_IMAGE,
            ],
            env={**os.environ, "GITHUB_PERSONAL_ACCESS_TOKEN": pat},
        )
    raise RuntimeError(
        "Neither a github-mcp-server binary nor docker is available to run "
        "the GitHub MCP server."
    )


def build_github_toolset(tool_filter: list[str]) -> McpToolset:
    return McpToolset(
        connection_params=StdioConnectionParams(
            server_params=_server_params(), timeout=60.0
        ),
        tool_filter=tool_filter,
    )


def preflight() -> None:
    """Fail a pipeline run up front if the GitHub MCP server cannot even
    start. Without this, a broken binary just makes ADK run Context Agent
    with no tools, and it hallucinates the repo instead of erroring."""
    params = _server_params()
    if params.command == "docker":
        return  # local fallback; docker surfaces its own errors
    try:
        subprocess.run(
            [params.command, "--version"],
            capture_output=True, timeout=15, stdin=subprocess.DEVNULL,
        )
    except OSError as e:
        # the binary is there but cannot be executed (missing loader, bad
        # arch, permissions): the failure mode we want to catch early.
        raise RuntimeError(
            f"github-mcp-server preflight failed ({params.command}): {e}"
        ) from e
    except subprocess.TimeoutExpired:
        pass  # it executed, just did not answer --version quickly; fine
