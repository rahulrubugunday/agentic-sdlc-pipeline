"""Standalone runner for Code Agent, including its self-loop.

Phase 2: exercises Code Agent on its own, using Context/Requirements/Design
Agent's real recorded output as fixtures. Unlike the earlier runners, this
one is not a single call, it implements the feedback loop 1 described in
CLAUDE.md: Code Agent writes files and tests, they run in the subprocess
sandbox, and failures get fed back to Code Agent to regenerate, up to
MAX_ATTEMPTS times, before handing off.

Usage:
    GOOGLE_API_KEY=... python3 -m app.agents.run_code_agent
"""

import asyncio
import json
import os
import sys

from dotenv import load_dotenv
from google.adk.runners import InMemoryRunner
from google.genai import types

from app.agents.code_agent import build_code_agent
from app.sandbox.executor import execute

load_dotenv()

FIXTURES_DIR = os.path.join(os.path.dirname(__file__), "fixtures")
ISSUE_PATH = os.path.join(FIXTURES_DIR, "mock_issue.json")
CONTEXT_OUTPUT_PATH = os.path.join(FIXTURES_DIR, "mock_context_output.json")
REQUIREMENTS_OUTPUT_PATH = os.path.join(FIXTURES_DIR, "mock_requirements_output.json")
DESIGN_OUTPUT_PATH = os.path.join(FIXTURES_DIR, "mock_design_output.json")
REPO_MIRROR_DIR = os.path.join(FIXTURES_DIR, "repo_mirror")

MAX_ATTEMPTS = 3


def load_json(path: str) -> dict:
    with open(path) as f:
        return json.load(f)


def parse_agent_json(text: str) -> dict:
    return json.loads(text.strip().strip("`").removeprefix("json").strip())


def format_initial_message(issue: dict, requirements: dict, design: dict) -> str:
    return (
        f"Repository: {issue['repo_full_name']}\n"
        f"Issue #{issue['issue_number']}: {issue['issue_title']}\n\n"
        f"{issue['issue_body']}\n\n"
        f"--- Requirements spec ---\n{json.dumps(requirements, indent=2)}\n\n"
        f"--- Design Agent's approach ---\n{json.dumps(design, indent=2)}"
    )


def format_retry_message(result) -> str:
    return (
        "The previous attempt's tests failed. Fix the root cause and "
        "resubmit both files and tests as a full JSON object in the same "
        "shape as before.\n\n"
        f"pytest return code: {result.returncode}\n\n"
        f"--- stdout ---\n{result.stdout}\n\n"
        f"--- stderr ---\n{result.stderr}"
    )


async def run_agent_turn(runner: InMemoryRunner, session_id: str, message: str) -> str:
    user_message = types.Content(role="user", parts=[types.Part(text=message)])
    final_text = ""
    async for event in runner.run_async(
        user_id="phase2-test",
        session_id=session_id,
        new_message=user_message,
    ):
        if event.content and event.content.parts:
            for part in event.content.parts:
                if part.text:
                    final_text += part.text
    return final_text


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

    agent = build_code_agent()
    runner = InMemoryRunner(agent=agent, app_name="code_agent_standalone")
    session = await runner.session_service.create_session(
        app_name="code_agent_standalone",
        user_id="phase2-test",
    )

    message = format_initial_message(issue, requirements, design)

    for attempt in range(1, MAX_ATTEMPTS + 1):
        print(f"\n=== Code Agent attempt {attempt}/{MAX_ATTEMPTS} ===")
        raw_output = await run_agent_turn(runner, session.id, message)

        try:
            parsed = parse_agent_json(raw_output)
        except (json.JSONDecodeError, AttributeError):
            print("Could not parse agent output as JSON:")
            print(raw_output)
            return

        files = {f["path"]: f["content"] for f in parsed.get("files", [])}
        tests = {t["path"]: t["content"] for t in parsed.get("tests", [])}
        print(f"Notes: {parsed.get('notes', '')}")
        print(f"Files changed: {list(files)}")
        print(f"Tests written: {list(tests)}")

        result = execute(files, tests, base_dir=REPO_MIRROR_DIR)
        print(f"pytest exit code: {result.returncode}")
        print(result.stdout)
        if result.stderr:
            print("--- stderr ---")
            print(result.stderr)

        if result.passed:
            print(f"\nCode Agent's own tests passed on attempt {attempt}. Handing off.")
            output_path = os.path.join(FIXTURES_DIR, "mock_code_output.json")
            with open(output_path, "w") as f:
                json.dump(parsed, f, indent=2)
            print(f"Saved final files/tests to {output_path}")
            return

        if attempt < MAX_ATTEMPTS:
            message = format_retry_message(result)

    print(f"\nCode Agent did not pass its own tests after {MAX_ATTEMPTS} attempts.")


if __name__ == "__main__":
    asyncio.run(main())
