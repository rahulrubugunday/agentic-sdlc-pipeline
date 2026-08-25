"""Standalone runner for Deploy Agent against fixed mock input.

Phase 2: exercises Deploy Agent on its own, using the real recorded
output from every prior agent. Unlike every other agent so far, this one
takes a real, visible action: it pushes a branch and opens a real pull
request against rahulrubugunday/sdlc-agent-demo on GitHub. Confirm before
running this against a repo you don't want a stray PR in.

Usage:
    GOOGLE_API_KEY=... python3 -m app.agents.run_deploy_agent
"""

import asyncio
import json
import os
import sys

from dotenv import load_dotenv
from google.adk.runners import InMemoryRunner
from google.genai import types

from app.agents.deploy_agent import build_deploy_agent

load_dotenv()

FIXTURES_DIR = os.path.join(os.path.dirname(__file__), "fixtures")
ISSUE_PATH = os.path.join(FIXTURES_DIR, "mock_issue.json")
CODE_OUTPUT_PATH = os.path.join(FIXTURES_DIR, "mock_code_output.json")
TEST_FILES_PATH = os.path.join(FIXTURES_DIR, "mock_test_agent_files.json")
DOCUMENTOR_OUTPUT_PATH = os.path.join(FIXTURES_DIR, "mock_documentor_output.md")


def load_json(path: str) -> dict:
    with open(path) as f:
        return json.load(f)


def parse_agent_json(text: str) -> dict:
    return json.loads(text.strip().strip("`").removeprefix("json").strip())


def format_message(issue, code_output, test_files, adr_markdown) -> str:
    code_files = "\n\n".join(
        f"--- {f['path']} ---\n{f['content']}" for f in code_output.get("files", [])
    )
    test_file_list = (
        test_files.get("regression_tests", []) + test_files.get("e2e_tests", [])
    )
    test_content = "\n\n".join(f"--- {t['path']} ---\n{t['content']}" for t in test_file_list)
    return (
        f"Repository: {issue['repo_full_name']}\n"
        f"Issue #{issue['issue_number']}: {issue['issue_title']}\n\n"
        f"--- Code Agent's files ---\n{code_files}\n\n"
        f"--- Test Agent's test files ---\n{test_content}\n\n"
        f"--- Documentor Agent's ADR (use verbatim in the PR body) ---\n{adr_markdown}"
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
    code_output = load_json(CODE_OUTPUT_PATH)
    test_files = load_json(TEST_FILES_PATH)
    with open(DOCUMENTOR_OUTPUT_PATH) as f:
        adr_markdown = f.read()

    agent = build_deploy_agent()
    runner = InMemoryRunner(agent=agent, app_name="deploy_agent_standalone")
    session = await runner.session_service.create_session(
        app_name="deploy_agent_standalone",
        user_id="phase2-test",
    )

    user_message = types.Content(
        role="user",
        parts=[types.Part(text=format_message(issue, code_output, test_files, adr_markdown))],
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

    print("=== Deploy Agent raw output ===")
    print(final_text)

    try:
        parsed = parse_agent_json(final_text)
        print(f"\nBranch: {parsed.get('branch')}")
        print(f"PR: {parsed.get('pr_url')}")
    except (json.JSONDecodeError, AttributeError):
        print("\n(Could not parse output as JSON, see raw output above.)")


if __name__ == "__main__":
    asyncio.run(main())
