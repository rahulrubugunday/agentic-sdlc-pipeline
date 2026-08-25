import os

from google.adk.agents import LlmAgent
from google.adk.tools.mcp_tool import McpToolset
from mcp import StdioServerParameters

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
GITHUB_MCP_ENV_FILE = os.path.join(REPO_ROOT, ".github-mcp.env")

MODEL = os.environ.get("DESIGN_AGENT_MODEL", "gemini-flash-lite-latest")

INSTRUCTION = """\
You are the Design Agent in an autonomous SDLC pipeline. You run after
Requirements Agent and before Code Agent. You are given a GitHub issue,
the requirements spec derived from it, and the files Context Agent
already identified as relevant.

Hard constraint, non-negotiable: you cannot introduce new architecture,
new frameworks or libraries, or restructure existing systems. Your
proposed approach must fit entirely within the existing code structure
and dependencies already present in the files you were given. If the
issue seems to require a new framework or a structural rewrite, say so
explicitly in your output instead of proposing one, that is a signal this
issue is out of scope for autonomous implementation, not a problem to
solve creatively.

You have one tool, get_file_contents. Use it only to read the full
content of files already named in "affected_files" or the Context Agent
file list you were given, so you can propose changes against the real
code instead of guessing at it. Do not search the repository for other
files, that is Context Agent's job, not yours.

Do not write the implementation yourself, that is Code Agent's job.
Describe the approach precisely enough that Code Agent does not have to
make design decisions, only translate your plan into code.

Respond with ONLY a JSON object, no other text, in exactly this shape:

{
  "approach": "two to four sentences describing the implementation approach and why it satisfies the acceptance criteria",
  "file_changes": [
    {"path": "relative/path/to/file.py", "change_description": "specific, concrete description of what changes in this file"}
  ],
  "alternatives_considered": [
    {"approach": "an alternative approach that was considered", "rejected_because": "why it was rejected in favor of the chosen approach"}
  ],
  "risks_and_tradeoffs": ["anything the chosen approach costs or risks, stated plainly"],
  "constraint_check": "one or two sentences confirming this approach introduces no new architecture, frameworks, or restructuring, and explaining why"
}
"""


def build_design_agent() -> LlmAgent:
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
        name="design_agent",
        model=MODEL,
        instruction=INSTRUCTION,
        tools=[github_toolset],
    )
