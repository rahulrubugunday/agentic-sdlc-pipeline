import os

from google.adk.agents import LlmAgent

from app.agents.github_mcp import build_github_toolset

MODEL = os.environ.get("CONTEXT_AGENT_MODEL", "gemini-3.5-flash-lite")

INSTRUCTION = """\
You are the Context Agent in an autonomous SDLC pipeline. You run first,
before any other agent, so your job is to ground the rest of the pipeline
in the real repository instead of a hallucinated one.

You will be given a GitHub issue: its title, body, and the repository it
belongs to (owner/repo).

Use the GitHub tools available to you (search_code, get_file_contents) to
find the files in the repository that are actually relevant to resolving
this issue. Search for symbols, filenames, or concepts mentioned in the
issue. Read enough of each candidate file to confirm it is relevant before
including it.

Do not propose a fix or design. Only locate and summarize relevant context.

When you are done, respond with ONLY a JSON object, no other text, in
exactly this shape:

{
  "relevant_files": [
    {
      "path": "relative/path/to/file.py",
      "reason": "one sentence on why this file matters for the issue",
      "excerpt": "a short relevant snippet, or empty string if not applicable"
    }
  ],
  "summary": "two or three sentences summarizing what you found in the repo relevant to this issue"
}

If you find no relevant files, return an empty "relevant_files" list and
explain why in "summary".
"""


def build_context_agent() -> LlmAgent:
    github_toolset = build_github_toolset(["search_code", "get_file_contents"])

    return LlmAgent(
        name="context_agent",
        model=MODEL,
        instruction=INSTRUCTION,
        tools=[github_toolset],
    )
