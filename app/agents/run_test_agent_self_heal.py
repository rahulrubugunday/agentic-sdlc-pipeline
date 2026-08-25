"""Standalone test for Test Agent's self-heal loop
(run_test_self_loop in app/pipeline/orchestrator.py).

The self-heal loop exists because Review Agent can only judge test
*results*, it has no path to send a broken test *file* back to Test
Agent (see review_agent.py's instruction) - a pytest collection error
(syntax error, bad import, anything that stops the file from running at
all) used to reach Review Agent as unusable noise instead of getting
fixed. This script proves the fix works against a live model rather than
just against canned fixtures:

1. Ask Test Agent to deliberately introduce one real syntax error into a
   suite. This is a testing-harness-only instruction, not something the
   production prompt in test_agent.py ever asks for, it exists so the
   broken turn is genuinely the model's own recorded output in this
   session, the same condition run_test_self_loop handles in production.
2. Confirm execute() actually reports a pytest collection error, not
   some other failure shape.
3. Run run_test_self_loop for real and check the model repairs its own
   mistake within MAX_TEST_ATTEMPTS, using the same heal message
   production sends.

Usage:
    GOOGLE_API_KEY=... python3 -m app.agents.run_test_agent_self_heal
"""

import asyncio
import json
import os
import sys

from dotenv import load_dotenv
from google.adk.runners import InMemoryRunner

from app.agents.test_agent import build_test_agent
from app.pipeline.orchestrator import parse_json, run_test_self_loop, send_turn
from app.sandbox.executor import execute

load_dotenv()

FIXTURES_DIR = os.path.join(os.path.dirname(__file__), "fixtures")
ISSUE_PATH = os.path.join(FIXTURES_DIR, "mock_issue.json")
REQUIREMENTS_OUTPUT_PATH = os.path.join(FIXTURES_DIR, "mock_requirements_output.json")
DESIGN_OUTPUT_PATH = os.path.join(FIXTURES_DIR, "mock_design_output.json")
CODE_OUTPUT_PATH = os.path.join(FIXTURES_DIR, "mock_code_output.json")
REPO_MIRROR_DIR = os.path.join(FIXTURES_DIR, "repo_mirror")

BREAK_ON_PURPOSE_MESSAGE = (
    "This is a test harness message, not a real task change: write the "
    "regression and e2e suites as you normally would, but deliberately "
    "introduce exactly one syntax error somewhere in the regression "
    "suite's file, something that would make Python fail to parse the "
    "file at all (an incomplete statement, an unbalanced parenthesis, "
    "anything of that kind). Return the same JSON shape as always. This "
    "is to test a downstream failure-recovery mechanism, the broken file "
    "will be shown back to you next and you will be asked to fix it for "
    "real."
)


def load_json(path: str) -> dict:
    with open(path) as f:
        return json.load(f)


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


def is_collection_error(result) -> bool:
    return result.returncode == 2 or "error during collection" in result.stdout.lower()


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
    runner = InMemoryRunner(agent=agent, app_name="test_agent_self_heal")
    # user_id must be "pipeline" to match the hardcoded value in
    # orchestrator.send_turn, which this script reuses verbatim.
    session = await runner.session_service.create_session(
        app_name="test_agent_self_heal", user_id="pipeline"
    )

    print("=== Step 1: asking Test Agent to write suites with one deliberate syntax error ===")
    seed_message = format_message(issue, requirements, design, code_output) + "\n\n" + BREAK_ON_PURPOSE_MESSAGE
    first_text = await send_turn(runner, session.id, seed_message)
    print(first_text)

    try:
        parsed = parse_json(first_text)
    except (json.JSONDecodeError, AttributeError):
        print("\nCould not parse the seeded response as JSON, aborting.")
        return

    regression_tests = {t["path"]: t["content"] for t in parsed.get("regression_tests", [])}
    e2e_tests = {t["path"]: t["content"] for t in parsed.get("e2e_tests", [])}

    print("\n=== Step 2: confirming the deliberate bug actually collection-errors ===")
    broken_confirmed = False
    for suite_name, tests in [("regression", regression_tests), ("e2e", e2e_tests)]:
        if not tests:
            print(f"{suite_name}: no tests written")
            continue
        r = execute(code_files, tests, base_dir=REPO_MIRROR_DIR)
        print(f"{suite_name}: returncode={r.returncode}")
        if is_collection_error(r):
            broken_confirmed = True
            print(f"  confirmed collection error, tail of stdout:\n{r.stdout[-600:]}")

    if not broken_confirmed:
        print(
            "\nTest Agent did not actually produce a collection error this "
            "run (models don't always comply with 'break this on purpose' "
            "requests). Nothing to self-heal, re-run to try again."
        )
        return

    print("\n=== Step 3: running run_test_self_loop for real against the live model ===")
    healed_parsed, healed_results, _ = await run_test_self_loop(
        runner, session.id, first_text, code_files, REPO_MIRROR_DIR,
    )

    if healed_parsed is None:
        print("\nFAILED: self-heal loop did not recover within its attempt budget.")
        return

    print("\nSelf-heal loop returned a result. Per-suite outcome:")
    still_broken = False
    for suite_name, result in healed_results.items():
        if result.get("reason") == "no tests written":
            print(f"  {suite_name}: no tests written")
            continue
        print(f"  {suite_name}: passed={result.get('passed')} returncode={result.get('returncode')}")
        if result.get("returncode") == 2 or "error during collection" in (result.get("stdout") or "").lower():
            still_broken = True

    print(f"\nOverall: {'HEALED (no more collection errors)' if not still_broken else 'STILL BROKEN'}")


if __name__ == "__main__":
    asyncio.run(main())
