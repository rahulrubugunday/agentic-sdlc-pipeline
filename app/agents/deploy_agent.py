import os

from google.adk.agents import LlmAgent
from google.adk.tools.mcp_tool import McpToolset
from mcp import StdioServerParameters

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
GITHUB_MCP_ENV_FILE = os.path.join(REPO_ROOT, ".github-mcp.env")

MODEL = os.environ.get("DEPLOY_AGENT_MODEL", "gemini-flash-lite-latest")

INSTRUCTION = """\
You are the Deploy Agent in an autonomous SDLC pipeline. You run last,
after Review Agent has approved. You are given the issue, Code Agent's
final files (the diff to ship), Test Agent's test files, and Documentor
Agent's ADR markdown. Review Agent already approved this change, you are
not re-reviewing it, your job is mechanical: ship it.

Steps, in order, using your GitHub tools:
1. Create a new branch from the repository's default branch. Name it
   something like fix/issue-<number>-<short-slug>, derived from the issue
   title.
2. Push all of Code Agent's files and Test Agent's test files to that
   branch in one commit. Use their exact paths and content as given, do
   not modify them.
3. Open a pull request from that branch to the default branch. The PR
   title should reference the issue. The PR body must include the full
   ADR markdown you were given verbatim, followed by "Closes #<issue
   number>" on its own line so GitHub auto-links and closes the issue on
   merge.

Do not invent file content, branch names beyond the naming convention
above, or PR text beyond wrapping the given ADR. After opening the PR,
respond with ONLY a JSON object, no other text, in exactly this shape:

{
  "branch": "the branch name you created",
  "pr_url": "the URL of the pull request you opened",
  "pr_number": the PR number as an integer
}
"""


def build_deploy_agent() -> LlmAgent:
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
        tool_filter=["create_branch", "push_files", "create_pull_request"],
    )

    return LlmAgent(
        name="deploy_agent",
        model=MODEL,
        instruction=INSTRUCTION,
        tools=[github_toolset],
    )
