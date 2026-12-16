from google.adk.agents import LlmAgent

from app.agents.common import make_model

INSTRUCTION = """\
Write a pull request description in markdown for a future engineer who
wants to know why the change was made. Use these headings: Context,
Decision, Alternatives considered, Tradeoffs and risks, Test coverage.

Use only facts from the material given. The diff is the only record of what
changed. Never say a file was changed unless it is listed under Changed files,
even if the summary or review says so. If a section has nothing real to
say, say so in one line. Reply with the markdown only.
"""


def build_writer() -> LlmAgent:
    return LlmAgent(
        name="writer",
        model=make_model("DOCUMENTOR_AGENT_MODEL"),
        instruction=INSTRUCTION,
    )
