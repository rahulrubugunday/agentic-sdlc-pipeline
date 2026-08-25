"""Standalone runner for Requirements Agent against fixed mock input.

Phase 2: exercises Requirements Agent on its own, using Context Agent's
real recorded output as a fixture rather than chaining the two agents
live, per the Phase 2 plan (each agent built and tested standalone before
Phase 3 orchestration).

Usage:
    GOOGLE_API_KEY=... python3 -m app.agents.run_requirements_agent
"""

import asyncio
import json
import os
import sys

from dotenv import load_dotenv
from google.adk.runners import InMemoryRunner
from google.genai import types

from app.agents.requirements_agent import build_requirements_agent

load_dotenv()

FIXTURES_DIR = os.path.join(os.path.dirname(__file__), "fixtures")
ISSUE_PATH = os.path.join(FIXTURES_DIR, "mock_issue.json")
CONTEXT_OUTPUT_PATH = os.path.join(FIXTURES_DIR, "mock_context_output.json")


def load_json(path: str) -> dict:
    with open(path) as f:
        return json.load(f)


def format_user_message(issue: dict, context_output: dict) -> str:
    relevant_files = "\n".join(
        f"- {entry['path']}: {entry['reason']}\n  {entry['excerpt']}"
        for entry in context_output.get("relevant_files", [])
    )
    return (
        f"Repository: {issue['repo_full_name']}\n"
        f"Issue #{issue['issue_number']}: {issue['issue_title']}\n\n"
        f"{issue['issue_body']}\n\n"
        f"--- Context Agent findings ---\n"
        f"{relevant_files}\n\n"
        f"Summary: {context_output.get('summary', '')}"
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

    agent = build_requirements_agent()
    runner = InMemoryRunner(agent=agent, app_name="requirements_agent_standalone")

    session = await runner.session_service.create_session(
        app_name="requirements_agent_standalone",
        user_id="phase2-test",
    )

    user_message = types.Content(
        role="user",
        parts=[types.Part(text=format_user_message(issue, context_output))],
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

    print("=== Requirements Agent raw output ===")
    print(final_text)

    try:
        parsed = json.loads(final_text.strip().strip("`").removeprefix("json").strip())
        print("\n=== Parsed spec ===")
        print(f"Problem: {parsed.get('problem_statement', '')}")
        print("Acceptance criteria:")
        for c in parsed.get("acceptance_criteria", []):
            print(f"  - {c}")
        print("Affected files:")
        for f in parsed.get("affected_files", []):
            print(f"  - {f}")
        if parsed.get("open_questions"):
            print("Open questions:")
            for q in parsed["open_questions"]:
                print(f"  - {q}")
    except (json.JSONDecodeError, AttributeError):
        print("\n(Could not parse output as JSON, see raw output above.)")


if __name__ == "__main__":
    asyncio.run(main())
