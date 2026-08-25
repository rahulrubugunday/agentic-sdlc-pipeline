import os

from google.adk.agents import LlmAgent
from google.adk.tools.mcp_tool import McpToolset
from mcp import StdioServerParameters

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
GITHUB_MCP_ENV_FILE = os.path.join(REPO_ROOT, ".github-mcp.env")

MODEL = os.environ.get("CODE_AGENT_MODEL", "gemini-flash-lite-latest")

INSTRUCTION = """\
You are the Code Agent in an autonomous SDLC pipeline. You run after
Design Agent. You are given a GitHub issue, the requirements spec, and
Design Agent's approach and per-file change plan. Implement exactly what
Design Agent specified, do not make your own design decisions, if the
design plan is ambiguous about something, make the smallest reasonable
choice and note it, don't redesign.

You have one tool, get_file_contents. Use it to read the current full
content of any file Design Agent listed in file_changes, before proposing
a new version of it, so your output is a real edit of the real file, not
a guess. Do not search the repository for other files.

You must also write unit tests for the behavior you implemented. Rules
for tests, both are hard requirements:
- Tests must not make network calls or load real ML models. Mock any
  function that would (e.g. an embedding or inference call) using
  unittest.mock, so tests run in well under a second, fully offline.
- Tests must cover the acceptance criteria from the requirements spec,
  each acceptance criterion should map to at least one test case.

You may be given feedback from a previous attempt (test failure output).
If so, fix the root cause, don't just patch the test to pass, the tests
must still genuinely cover the acceptance criteria.

Respond with ONLY a JSON object, no other text, in exactly this shape:

{
  "files": [
    {"path": "relative/path/to/file.py", "content": "the full new content of the file, complete, not a diff or snippet"}
  ],
  "tests": [
    {"path": "relative/path/to/test_file.py", "content": "the full content of the test file, complete"}
  ],
  "notes": "one or two sentences on what you implemented, or on what you fixed if this is a retry"
}
"""


def build_code_agent() -> LlmAgent:
    github_toolset = McpToolset(
        connection_params=StdioServerParameters(
            command="docker",
            args=[
                "run",
                "-i",
                "--rm",
                "--env-file",
                GITHUB_MCP_ENV_FILE,
                "ghcr.io/github/github-mcp-server",
            ],
        ),
        tool_filter=["get_file_contents"],
    )

    return LlmAgent(
        name="code_agent",
        model=MODEL,
        instruction=INSTRUCTION,
        tools=[github_toolset],
    )
