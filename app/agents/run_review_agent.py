"""Standalone runner for Review Agent against fixed mock input.

Phase 2: exercises Review Agent on its own, using the real recorded
output from every prior agent as fixtures, including Test Agent's actual
regression/e2e results (one of which genuinely failed due to a mocking
bug in the test itself, not the product code, a real case for whether
Review Agent can tell the difference).

Usage:
    GOOGLE_API_KEY=... python3 -m app.agents.run_review_agent
"""

import asyncio
import json
import os
import sys

from dotenv import load_dotenv
from google.adk.runners import InMemoryRunner
from google.genai import types

from app.agents.review_agent import build_review_agent

load_dotenv()

FIXTURES_DIR = os.path.join(os.path.dirname(__file__), "fixtures")
ISSUE_PATH = os.path.join(FIXTURES_DIR, "mock_issue.json")
REQUIREMENTS_OUTPUT_PATH = os.path.join(FIXTURES_DIR, "mock_requirements_output.json")
DESIGN_OUTPUT_PATH = os.path.join(FIXTURES_DIR, "mock_design_output.json")
CODE_OUTPUT_PATH = os.path.join(FIXTURES_DIR, "mock_code_output.json")
TEST_OUTPUT_PATH = os.path.join(FIXTURES_DIR, "mock_test_output.json")


def load_json(path: str) -> dict:
    with open(path) as f:
        return json.load(f)


def parse_agent_json(text: str) -> dict:
    return json.loads(text.strip().strip("`").removeprefix("json").strip())


def format_message(issue, requirements, design, code_output, test_output) -> str:
    file_diffs = "\n\n".join(
        f"--- {f['path']} ---\n{f['content']}" for f in code_output.get("files", [])
    )
    return (
        f"Repository: {issue['repo_full_name']}\n"
        f"Issue #{issue['issue_number']}: {issue['issue_title']}\n\n"
        f"{issue['issue_body']}\n\n"
        f"--- Requirements spec ---\n{json.dumps(requirements, indent=2)}\n\n"
        f"--- Design Agent's approach ---\n{json.dumps(design, indent=2)}\n\n"
        f"--- Code Agent's final files (the diff) ---\n{file_diffs}\n\n"
        f"--- Code Agent's notes ---\n{code_output.get('notes', '')}\n\n"
        f"--- Test Agent results ---\n{json.dumps(test_output, indent=2)}"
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

    agent = build_review_agent()
    runner = InMemoryRunner(agent=agent, app_name="review_agent_standalone")
    session = await runner.session_service.create_session(
        app_name="review_agent_standalone",
        user_id="phase2-test",
    )

    user_message = types.Content(
        role="user",
        parts=[types.Part(text=format_message(issue, requirements, design, code_output, test_output))],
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

    print("=== Review Agent raw output ===")
    print(final_text)

    try:
        parsed = parse_agent_json(final_text)
    except (json.JSONDecodeError, AttributeError):
        print("\n(Could not parse output as JSON.)")
        return

    print(f"\n=== Verdict: {parsed.get('verdict')} ===")
    print("Diff critique:")
    for c in parsed.get("diff_critique", []):
        print(f"  - {c}")
    print("Design critique:")
    for c in parsed.get("design_critique", []):
        print(f"  - {c}")
    print(f"\nTest analysis: {parsed.get('test_analysis', '')}")
    if parsed.get("feedback_for_code_agent"):
        print(f"\nFeedback for Code Agent: {parsed['feedback_for_code_agent']}")

    output_path = os.path.join(FIXTURES_DIR, "mock_review_output.json")
    with open(output_path, "w") as f:
        json.dump(parsed, f, indent=2)
    print(f"\nSaved review to {output_path}")


if __name__ == "__main__":
    asyncio.run(main())
