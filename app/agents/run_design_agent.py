"""Standalone runner for Design Agent against fixed mock input.

Phase 2: exercises Design Agent on its own, using Context Agent's and
Requirements Agent's real recorded output as fixtures rather than
chaining the pipeline live, per the Phase 2 plan.

Usage:
    GOOGLE_API_KEY=... python3 -m app.agents.run_design_agent
"""

import asyncio
import json
import os
import sys

from dotenv import load_dotenv
from google.adk.runners import InMemoryRunner
from google.genai import types

from app.agents.design_agent import build_design_agent

load_dotenv()

FIXTURES_DIR = os.path.join(os.path.dirname(__file__), "fixtures")
ISSUE_PATH = os.path.join(FIXTURES_DIR, "mock_issue.json")
CONTEXT_OUTPUT_PATH = os.path.join(FIXTURES_DIR, "mock_context_output.json")
REQUIREMENTS_OUTPUT_PATH = os.path.join(FIXTURES_DIR, "mock_requirements_output.json")


def load_json(path: str) -> dict:
    with open(path) as f:
        return json.load(f)


def format_user_message(issue: dict, context_output: dict, requirements: dict) -> str:
    relevant_files = "\n".join(
        f"- {entry['path']}: {entry['reason']}"
        for entry in context_output.get("relevant_files", [])
    )
    return (
        f"Repository: {issue['repo_full_name']}\n"
        f"Issue #{issue['issue_number']}: {issue['issue_title']}\n\n"
        f"{issue['issue_body']}\n\n"
        f"--- Context Agent found these relevant files ---\n"
        f"{relevant_files}\n\n"
        f"--- Requirements spec ---\n"
        f"{json.dumps(requirements, indent=2)}"
    )


async def main() -> None:
    if not os.environ.get("GOOGLE_API_KEY"):
        print(
            "GOOGLE_API_KEY is not set. Get a free key from https://aistudio.google.com "
            "and export it before running this script.",
            file=sys.stderr,
        )
        sys.exit(1)

    issue = load_json(ISSUE_PATH)
    context_output = load_json(CONTEXT_OUTPUT_PATH)
    requirements = load_json(REQUIREMENTS_OUTPUT_PATH)

    agent = build_design_agent()
    runner = InMemoryRunner(agent=agent, app_name="design_agent_standalone")

    session = await runner.session_service.create_session(
        app_name="design_agent_standalone",
        user_id="phase2-test",
    )

    user_message = types.Content(
        role="user",
        parts=[types.Part(text=format_user_message(issue, context_output, requirements))],
    )

    final_text = ""
    async for event in runner.run_async(
        user_id="phase2-test",
        session_id=session.id,
        new_message=user_message,
    ):
        if event.content and event.content.parts:
            for part in event.content.parts:
                if part.text:
                    final_text += part.text

    print("=== Design Agent raw output ===")
    print(final_text)

    try:
        parsed = json.loads(final_text.strip().strip("`").removeprefix("json").strip())
        print("\n=== Parsed design ===")
        print(f"Approach: {parsed.get('approach', '')}")
        print("File changes:")
        for fc in parsed.get("file_changes", []):
            print(f"  - {fc['path']}: {fc['change_description']}")
        print("Alternatives considered:")
        for alt in parsed.get("alternatives_considered", []):
            print(f"  - {alt['approach']} (rejected: {alt['rejected_because']})")
        print(f"Constraint check: {parsed.get('constraint_check', '')}")
    except (json.JSONDecodeError, AttributeError):
        print("\n(Could not parse output as JSON, see raw output above.)")


if __name__ == "__main__":
    asyncio.run(main())
