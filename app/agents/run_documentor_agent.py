"""Standalone runner for Documentor Agent against fixed mock input.

Phase 2: exercises Documentor Agent on its own, synthesizing the full
recorded run history from every prior agent's fixture into an ADR-style
markdown doc. Output is markdown text, not JSON, since this becomes the
doc Deploy Agent attaches to the PR.

Usage:
    GOOGLE_API_KEY=... python3 -m app.agents.run_documentor_agent
"""

import asyncio
import json
import os
import sys

from dotenv import load_dotenv
from google.adk.runners import InMemoryRunner
from google.genai import types

from app.agents.documentor_agent import build_documentor_agent

load_dotenv()

FIXTURES_DIR = os.path.join(os.path.dirname(__file__), "fixtures")
ISSUE_PATH = os.path.join(FIXTURES_DIR, "mock_issue.json")
REQUIREMENTS_OUTPUT_PATH = os.path.join(FIXTURES_DIR, "mock_requirements_output.json")
DESIGN_OUTPUT_PATH = os.path.join(FIXTURES_DIR, "mock_design_output.json")
CODE_OUTPUT_PATH = os.path.join(FIXTURES_DIR, "mock_code_output.json")
TEST_OUTPUT_PATH = os.path.join(FIXTURES_DIR, "mock_test_output.json")
REVIEW_OUTPUT_PATH = os.path.join(FIXTURES_DIR, "mock_review_output.json")


def load_json(path: str) -> dict:
    with open(path) as f:
        return json.load(f)


def format_message(issue, requirements, design, code_output, test_output, review_output) -> str:
    return (
        f"Repository: {issue['repo_full_name']}\n"
        f"Issue #{issue['issue_number']}: {issue['issue_title']}\n\n"
        f"{issue['issue_body']}\n\n"
        f"--- Requirements spec ---\n{json.dumps(requirements, indent=2)}\n\n"
        f"--- Design Agent's approach ---\n{json.dumps(design, indent=2)}\n\n"
        f"--- Code Agent's notes and changed files ---\n"
        f"Notes: {code_output.get('notes', '')}\n"
        f"Files changed: {[f['path'] for f in code_output.get('files', [])]}\n\n"
        f"--- Test Agent results ---\n{json.dumps(test_output, indent=2)}\n\n"
        f"--- Review Agent verdict ---\n{json.dumps(review_output, indent=2)}"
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
    requirements = load_json(REQUIREMENTS_OUTPUT_PATH)
    design = load_json(DESIGN_OUTPUT_PATH)
    code_output = load_json(CODE_OUTPUT_PATH)
    test_output = load_json(TEST_OUTPUT_PATH)
    review_output = load_json(REVIEW_OUTPUT_PATH)

    agent = build_documentor_agent()
    runner = InMemoryRunner(agent=agent, app_name="documentor_agent_standalone")
    session = await runner.session_service.create_session(
        app_name="documentor_agent_standalone",
        user_id="phase2-test",
    )

    user_message = types.Content(
        role="user",
        parts=[types.Part(text=format_message(
            issue, requirements, design, code_output, test_output, review_output
        ))],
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

    print("=== Documentor Agent output (ADR markdown) ===")
    print(final_text)

    output_path = os.path.join(FIXTURES_DIR, "mock_documentor_output.md")
    with open(output_path, "w") as f:
        f.write(final_text)
    print(f"\nSaved ADR to {output_path}")


if __name__ == "__main__":
    asyncio.run(main())
