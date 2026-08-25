"""Standalone runner for Test Agent against fixed mock input.

Phase 2: exercises Test Agent on its own, using Context/Requirements/
Design/Code Agent's real recorded output as fixtures. Unlike Code Agent,
Test Agent does not self-loop, it reports regression and end-to-end
results for Review Agent to act on (feedback loop 2 routes back to Code
Agent on failure, that routing itself is Phase 3 orchestration, not
built here).

Usage:
    GOOGLE_API_KEY=... python3 -m app.agents.run_test_agent
"""

import asyncio
import json
import os
import sys

from dotenv import load_dotenv
from google.adk.runners import InMemoryRunner
from google.genai import types

from app.agents.test_agent import build_test_agent
from app.sandbox.executor import execute

load_dotenv()

FIXTURES_DIR = os.path.join(os.path.dirname(__file__), "fixtures")
ISSUE_PATH = os.path.join(FIXTURES_DIR, "mock_issue.json")
REQUIREMENTS_OUTPUT_PATH = os.path.join(FIXTURES_DIR, "mock_requirements_output.json")
DESIGN_OUTPUT_PATH = os.path.join(FIXTURES_DIR, "mock_design_output.json")
CODE_OUTPUT_PATH = os.path.join(FIXTURES_DIR, "mock_code_output.json")
REPO_MIRROR_DIR = os.path.join(FIXTURES_DIR, "repo_mirror")


def load_json(path: str) -> dict:
    with open(path) as f:
        return json.load(f)


def parse_agent_json(text: str) -> dict:
    return json.loads(text.strip().strip("`").removeprefix("json").strip())


def format_message(issue: dict, requirements: dict, design: dict, code_output: dict) -> str:
    return (
        f"Repository: {issue['repo_full_name']}\n"
        f"Issue #{issue['issue_number']}: {issue['issue_title']}\n\n"
        f"{issue['issue_body']}\n\n"
        f"--- Requirements spec ---\n{json.dumps(requirements, indent=2)}\n\n"
        f"--- Design Agent's approach ---\n{json.dumps(design, indent=2)}\n\n"
        f"--- Code Agent's final files ---\n"
        f"{json.dumps([f['path'] for f in code_output.get('files', [])])}\n"
        f"--- Code Agent's own tests (already passing, do not duplicate these) ---\n"
        f"{json.dumps([t['path'] for t in code_output.get('tests', [])])}\n"
        f"Notes from Code Agent: {code_output.get('notes', '')}"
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

    code_files = {f["path"]: f["content"] for f in code_output.get("files", [])}

    agent = build_test_agent()
    runner = InMemoryRunner(agent=agent, app_name="test_agent_standalone")
    session = await runner.session_service.create_session(
        app_name="test_agent_standalone",
        user_id="phase2-test",
    )

    user_message = types.Content(
        role="user",
        parts=[types.Part(text=format_message(issue, requirements, design, code_output))],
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

    print("=== Test Agent raw output ===")
    print(final_text)

    try:
        parsed = parse_agent_json(final_text)
    except (json.JSONDecodeError, AttributeError):
        print("\n(Could not parse output as JSON, stopping here.)")
        return

    regression_tests = {t["path"]: t["content"] for t in parsed.get("regression_tests", [])}
    e2e_tests = {t["path"]: t["content"] for t in parsed.get("e2e_tests", [])}

    print(f"\nNotes: {parsed.get('notes', '')}")

    summary = {}
    for suite_name, tests in [("regression", regression_tests), ("e2e", e2e_tests)]:
        if not tests:
            print(f"\n=== {suite_name} suite: no tests written, skipping ===")
            summary[suite_name] = {"passed": None, "reason": "no tests written"}
            continue

        print(f"\n=== Running {suite_name} suite: {list(tests)} ===")
        result = execute(code_files, tests, base_dir=REPO_MIRROR_DIR)
        print(f"pytest exit code: {result.returncode}")
        print(result.stdout)
        if result.stderr:
            print("--- stderr ---")
            print(result.stderr)
        summary[suite_name] = {
            "passed": result.passed,
            "returncode": result.returncode,
            "stdout": result.stdout,
            "stderr": result.stderr,
        }

    output_path = os.path.join(FIXTURES_DIR, "mock_test_output.json")
    with open(output_path, "w") as f:
        json.dump({"regression": summary.get("regression"), "e2e": summary.get("e2e")}, f, indent=2)
    print(f"\nSaved test results to {output_path}")

    files_output_path = os.path.join(FIXTURES_DIR, "mock_test_agent_files.json")
    with open(files_output_path, "w") as f:
        json.dump(parsed, f, indent=2)
    print(f"Saved test file contents to {files_output_path}")

    overall_passed = all(
        s.get("passed") is not False for s in summary.values()
    )
    print(f"\nOverall: {'PASSED' if overall_passed else 'FAILED'}")


if __name__ == "__main__":
    asyncio.run(main())
