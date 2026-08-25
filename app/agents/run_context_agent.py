"""Standalone runner for Context Agent against a fixed mock issue.

Phase 2: exercises Context Agent on its own, outside the pipeline, to
confirm it can find relevant files in a real repo via the GitHub MCP
server. Not wired into the webhook yet, that's Phase 3.

Usage:
    GOOGLE_API_KEY=... python3 -m app.agents.run_context_agent
"""

import asyncio
import json
import os
import sys

from dotenv import load_dotenv
from google.adk.runners import InMemoryRunner
from google.genai import types

from app.agents.context_agent import build_context_agent

load_dotenv()

FIXTURE_PATH = os.path.join(os.path.dirname(__file__), "fixtures", "mock_issue.json")


def load_mock_issue() -> dict:
    with open(FIXTURE_PATH) as f:
        return json.load(f)


def format_user_message(issue: dict) -> str:
    return (
        f"Repository: {issue['repo_full_name']}\n"
        f"Issue #{issue['issue_number']}: {issue['issue_title']}\n\n"
        f"{issue['issue_body']}"
    )


async def main() -> None:
    if not os.environ.get("GOOGLE_API_KEY"):
        print(
            "GOOGLE_API_KEY is not set. Get a free key from https://aistudio.google.com "
            "and export it before running this script.",
            file=sys.stderr,
        )
        sys.exit(1)

    issue = load_mock_issue()
    agent = build_context_agent()
    runner = InMemoryRunner(agent=agent, app_name="context_agent_standalone")

    session = await runner.session_service.create_session(
        app_name="context_agent_standalone",
        user_id="phase2-test",
    )

    user_message = types.Content(
        role="user",
        parts=[types.Part(text=format_user_message(issue))],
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

    print("=== Context Agent raw output ===")
    print(final_text)

    try:
        parsed = json.loads(final_text.strip().strip("`").removeprefix("json").strip())
        print("\n=== Parsed relevant_files ===")
        for entry in parsed.get("relevant_files", []):
            print(f"- {entry['path']}: {entry['reason']}")
        print(f"\nSummary: {parsed.get('summary', '')}")
    except (json.JSONDecodeError, AttributeError):
        print("\n(Could not parse output as JSON, see raw output above.)")


if __name__ == "__main__":
    asyncio.run(main())
