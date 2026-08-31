"""Wires all 8 agents into one pipeline run, per CLAUDE.md's Phase 3 plan.

Sequence: Context -> Requirements -> Design -> Code (self-loop) -> Test ->
Review -> [loop back to Code on REQUEST_CHANGES] -> Documentor -> Deploy.

Each agent's output is written to RunStore as it completes, one field per
agent, matching CLAUDE.md's Firestore model. Both feedback loops live here
as real control flow instead of a human running each agent's script by
hand:
  - Feedback loop 1: Code Agent self-loops against its own unit tests
    (run_code_self_loop), same mechanism proven in Phase 2's
    run_code_agent.py, now reusable.
  - Feedback loop 2: Review Agent can send the run back to Code Agent
    with its feedback, which re-enters the Code Agent self-loop.

Test Agent also self-loops (run_test_self_loop), on a narrower condition
than Code Agent's: a pytest collection error (syntax error, bad import,
anything that stops a test file from even running) is an authoring bug in
the test file itself, not a real test result. Review Agent can only judge
test outcomes, it has no path to send a broken test file back to Test
Agent (see review_agent.py's instruction), so previously a collection
error reached Review Agent as zero-signal noise. This loop fixes that at
the source, before Review Agent ever sees it. A genuine failing assertion
is left untouched and passed through, that is real signal Review Agent
still needs to judge.

Reuses each agent's own message-formatting functions from its Phase 2
run_X_agent.py script rather than re-implementing prompt construction.
"""

import ast
import asyncio
import json
import os
import subprocess
import tempfile

from google.adk.runners import InMemoryRunner
from google.genai import types

from app.agents.context_agent import build_context_agent
from app.agents.requirements_agent import build_requirements_agent
from app.agents.design_agent import build_design_agent
from app.agents.code_agent import build_code_agent
from app.agents.test_agent import build_test_agent
from app.agents.review_agent import build_review_agent
from app.agents.documentor_agent import build_documentor_agent
from app.agents.github_mcp import load_github_pat, preflight as mcp_preflight

from app.agents.run_context_agent import format_user_message as format_context_message
from app.agents.run_requirements_agent import format_user_message as format_requirements_message
from app.agents.run_design_agent import format_user_message as format_design_message
from app.agents.run_code_agent import (
    format_initial_message as format_code_message,
    format_retry_message as format_sandbox_retry_message,
)
from app.agents.run_test_agent import format_message as format_test_message
from app.agents.run_review_agent import format_message as format_review_message
from app.agents.run_documentor_agent import format_message as format_documentor_message

from app.pipeline.deployer import deploy
from app.pipeline.run_store import get_run_store
from app.sandbox.executor import execute

MAX_CODE_ATTEMPTS = 3
MAX_REVIEW_LOOPS = 2
MAX_TEST_ATTEMPTS = 4


def parse_json(text: str) -> dict:
    return json.loads(text.strip().strip("`").removeprefix("json").strip())


_RULE = "-" * 60


def _log(run_id: str | None, msg: str) -> None:
    """One line per pipeline stage / loop event, to stdout so Cloud Run
    ships it to Cloud Logging. Filter the console with textPayload:"[pipeline".
    No-ops when run_id is None (the standalone agent runners)."""
    if run_id:
        print(f"[pipeline {run_id[:8]}] {msg}", flush=True)


def _stage(run_id: str | None, msg: str) -> None:
    """A major stage boundary: a dashed rule then the stage line, so the
    log stream reads as discrete stages."""
    _log(run_id, _RULE)
    _log(run_id, msg)


def clone_repo(repo_full_name: str, dest_dir: str, ref: str = "main") -> None:
    pat = load_github_pat()
    url = f"https://x-access-token:{pat}@github.com/{repo_full_name}.git"
    subprocess.run(
        ["git", "clone", "--depth", "1", "--branch", ref, url, dest_dir],
        check=True,
        capture_output=True,
        text=True,
    )


RATE_LIMIT_MAX_RETRIES = 8
RATE_LIMIT_BACKOFF_SECONDS = 32

# The Gemini free tier is 15 requests/minute per model. Running 8 agents
# back to back, several of them multi-turn for tool use, blows through
# that in seconds. PACE_SECONDS is a fixed gap before every model turn so
# the steady-state request rate stays under the limit instead of relying
# on backoff to dig out of a hole. Overridable so a paid key can set it
# to 0.
PACE_SECONDS = float(os.environ.get("PIPELINE_PACE_SECONDS", "8"))


def _retry_backoff(exc: BaseException) -> float | None:
    """Seconds to back off before retrying this exception, or None to not
    retry it.

    A 429 reaches here in more than one shape: a raw google.genai
    ClientError, ADK's google_llm._ResourceExhaustedError wrapping it, or
    that re-raised out of the workflow runner. Match on content, not type.

    An MCP session failure ("[Errno 2]" spawning github-mcp-server) is a
    transient race under load: when the toolset fails to load, ADK runs
    the agent tool-less and the model hallucinates, so retry it rather
    than accept a degraded turn. Short backoff, it is a spawn race not a
    quota wall."""
    if getattr(exc, "code", None) == 429:
        return RATE_LIMIT_BACKOFF_SECONDS
    text = str(exc)
    if "RESOURCE_EXHAUSTED" in text or "429" in text:
        return RATE_LIMIT_BACKOFF_SECONDS
    if "MCP session" in text or "McpToolset" in text:
        return 3.0
    return None


async def send_turn(runner: InMemoryRunner, session_id: str, message: str) -> str:
    """Every model turn in the pipeline goes through here, so this is the
    one place to pace and to absorb transient failures. Paces first, then
    retries 429s and MCP spawn races with a backoff."""
    user_message = types.Content(role="user", parts=[types.Part(text=message)])
    for attempt in range(1, RATE_LIMIT_MAX_RETRIES + 1):
        if PACE_SECONDS:
            await asyncio.sleep(PACE_SECONDS)
        try:
            final_text = ""
            async for event in runner.run_async(
                user_id="pipeline", session_id=session_id, new_message=user_message
            ):
                if event.content and event.content.parts:
                    for part in event.content.parts:
                        if part.text:
                            final_text += part.text
            return final_text
        except Exception as e:
            backoff = _retry_backoff(e)
            if backoff is not None and attempt < RATE_LIMIT_MAX_RETRIES:
                await asyncio.sleep(backoff)
                continue
            raise


async def run_agent_once(agent, app_name: str, message: str) -> str:
    runner = InMemoryRunner(agent=agent, app_name=app_name)
    session = await runner.session_service.create_session(app_name=app_name, user_id="pipeline")
    return await send_turn(runner, session.id, message)


JSON_FORMAT_RETRY_MESSAGE = (
    "Your previous response was not valid JSON. Resend the exact same "
    "content, corrected to be strictly valid JSON, no other text."
)


async def run_agent_json(agent, app_name: str, message: str, max_attempts: int = 2) -> dict:
    """Same as run_agent_once, but retries once on malformed JSON before
    giving up. The free-tier flash-lite stand-in model occasionally emits
    JSON with a stray unquoted key, this is a real recurring failure mode
    across every JSON-producing agent, not something worth special-casing
    per agent."""
    runner = InMemoryRunner(agent=agent, app_name=app_name)
    session = await runner.session_service.create_session(app_name=app_name, user_id="pipeline")
    text = await send_turn(runner, session.id, message)
    for attempt in range(1, max_attempts + 1):
        try:
            return parse_json(text)
        except (json.JSONDecodeError, AttributeError):
            if attempt == max_attempts:
                raise
            text = await send_turn(runner, session.id, JSON_FORMAT_RETRY_MESSAGE)


async def run_code_self_loop(
    runner: InMemoryRunner, session_id: str, response_text: str, repo_dir: str,
    store=None, run_id: str | None = None, log_key: str = "code_self_loop_attempts",
) -> tuple[dict | None, str]:
    """Feedback loop 1. Returns (code_output, last_raw_text). code_output is
    None if the agent never got its own tests passing within the attempt
    budget, the caller decides how to treat that.

    If store/run_id are given, every attempt's outcome (parse failure or
    pytest output) is appended under log_key, so a run that never passes
    still leaves behind why, instead of just a bare failed_code_self_loop
    status with nothing to debug from."""
    attempts_log = []

    def log_attempt(entry: dict) -> None:
        attempts_log.append(entry)
        if store is not None and run_id is not None:
            store.write_field(run_id, log_key, attempts_log)

    text = response_text
    for attempt in range(1, MAX_CODE_ATTEMPTS + 1):
        try:
            parsed = parse_json(text)
        except (json.JSONDecodeError, AttributeError):
            log_attempt({"attempt": attempt, "outcome": "malformed_json", "raw_text": text})
            _log(run_id, f"code: self-loop attempt {attempt} -> malformed_json")
            if attempt == MAX_CODE_ATTEMPTS:
                return None, text
            text = await send_turn(runner, session_id, JSON_FORMAT_RETRY_MESSAGE)
            continue
        files = {f["path"]: f["content"] for f in parsed.get("files", [])}
        tests = {t["path"]: t["content"] for t in parsed.get("tests", [])}
        result = execute(files, tests, base_dir=repo_dir)
        _log(run_id, f"code: self-loop attempt {attempt} -> "
                     f"{'tests_passed' if result.passed else 'tests_failed'}")
        log_attempt({
            "attempt": attempt,
            "outcome": "tests_passed" if result.passed else "tests_failed",
            "files": list(files),
            "tests": list(tests),
            "returncode": result.returncode,
            "stdout": result.stdout,
            "stderr": result.stderr,
        })
        if result.passed:
            return parsed, text
        if attempt < MAX_CODE_ATTEMPTS:
            text = await send_turn(runner, session_id, format_sandbox_retry_message(result))
    return None, text


def _first_syntax_error(files: dict[str, str]) -> str | None:
    """A generated test file that is not valid Python never gets to run.
    pytest reports that as a collection error, but catching it here is
    faster and gives the agent a precise message to fix."""
    for path, content in files.items():
        try:
            ast.parse(content, filename=path)
        except SyntaxError as e:
            return f"{path}: {type(e).__name__}: {e}"
    return None


def format_test_self_heal_message(broken: dict) -> str:
    sections = []
    for suite_name, result in broken.items():
        if result.get("invalid_baseline"):
            why = (
                f"Your {suite_name} suite fails against the CURRENT "
                "unmodified code, before Code Agent's change is applied. A "
                "regression suite must pass against the current code by "
                "definition. Either it asserts behavior that does not "
                "exist yet (move that to the e2e suite), or its mocks / "
                "patches / imports are wrong. Correct it so it passes "
                "against the current code."
            )
        else:
            why = (
                f"Your {suite_name} suite failed before any test could "
                "run (a syntax error or other authoring bug in the file "
                "itself, not a real test result). Fix what stops it from "
                "executing without changing what it asserts."
            )
        sections.append(
            f"--- {suite_name} suite ---\n{why}\n"
            f"pytest return code: {result['returncode']}\n"
            f"stdout:\n{result['stdout']}\n"
            f"stderr:\n{result['stderr']}"
        )
    return (
        "Resubmit the exact same JSON shape as before with corrected test "
        "content, addressing each issue below.\n\n" + "\n\n".join(sections)
    )


async def run_test_self_loop(
    runner: InMemoryRunner, session_id: str, response_text: str,
    code_files: dict, repo_dir: str,
    store=None, run_id: str | None = None, log_key: str = "test_self_loop_attempts",
) -> tuple[dict | None, dict | None, str]:
    """Test Agent's self-heal loop. Routes a test back to Test Agent, not
    Review Agent, when the failure is the test's fault rather than the
    change's:
      - a pytest collection error (returncode 2 / "error during
        collection"): the file never ran at all.
      - a regression suite that fails against the UNMODIFIED repo: a
        regression test that does not pass before the change is a bad
        test by definition.
    A regression suite that passes against the unmodified repo but fails
    against Code Agent's change is a real regression and is passed
    through untouched, that is exactly the signal Review Agent judges.
    e2e tests are expected to fail pre-change, so they get only the
    collection check.

    Returns (parsed, results, last_raw_text). parsed/results are None if
    the problem persists after MAX_TEST_ATTEMPTS, the caller treats that
    as a hard pipeline failure the same way run_code_self_loop does."""
    attempts_log = []

    def log_attempt(entry: dict) -> None:
        attempts_log.append(entry)
        if store is not None and run_id is not None:
            store.write_field(run_id, log_key, attempts_log)

    text = response_text
    for attempt in range(1, MAX_TEST_ATTEMPTS + 1):
        try:
            parsed = parse_json(text)
        except (json.JSONDecodeError, AttributeError):
            log_attempt({"attempt": attempt, "outcome": "malformed_json", "raw_text": text})
            if attempt == MAX_TEST_ATTEMPTS:
                return None, None, text
            text = await send_turn(runner, session_id, JSON_FORMAT_RETRY_MESSAGE)
            continue

        regression_tests = {t["path"]: t["content"] for t in parsed.get("regression_tests", [])}
        e2e_tests = {t["path"]: t["content"] for t in parsed.get("e2e_tests", [])}

        results = {}
        broken = {}
        for suite_name, tests in [("regression", regression_tests), ("e2e", e2e_tests)]:
            if not tests:
                results[suite_name] = {"passed": None, "reason": "no tests written"}
                continue
            syntax_err = _first_syntax_error(tests)
            if syntax_err:
                results[suite_name] = {
                    "passed": False, "returncode": 2,
                    "stdout": f"test file does not parse: {syntax_err}", "stderr": "",
                }
                broken[suite_name] = results[suite_name]
                continue
            if suite_name == "regression":
                # A regression test must pass against the unmodified repo,
                # or it is a bad test (wrong assumption about existing
                # behavior, broken mock), not evidence about the change.
                # Route those back to Test Agent instead of letting Review
                # Agent read them as a real regression and burn the
                # Review->Code loop on an unfixable failure.
                baseline = execute({}, tests, base_dir=repo_dir)
                if not baseline.passed:
                    results[suite_name] = {
                        "passed": False, "returncode": baseline.returncode,
                        "stdout": baseline.stdout, "stderr": baseline.stderr,
                        "invalid_baseline": True,
                    }
                    broken[suite_name] = results[suite_name]
                    continue
            r = execute(code_files, tests, base_dir=repo_dir)
            results[suite_name] = {
                "passed": r.passed, "returncode": r.returncode,
                "stdout": r.stdout, "stderr": r.stderr,
            }
            if r.returncode == 2 or "error during collection" in r.stdout.lower():
                broken[suite_name] = results[suite_name]

        _outcome = "ran"
        if broken:
            _outcome = (
                "invalid_baseline"
                if any(b.get("invalid_baseline") for b in broken.values())
                else "collection_broken"
            )
        log_attempt({
            "attempt": attempt,
            "outcome": _outcome,
            "broken_suites": list(broken),
        })
        _log(run_id, f"test: self-heal attempt {attempt} -> {_outcome}"
                     + (f" {list(broken)}" if broken else ""))

        if not broken:
            return parsed, results, text
        if attempt == MAX_TEST_ATTEMPTS:
            return None, None, text
        text = await send_turn(runner, session_id, format_test_self_heal_message(broken))

    return None, None, text


def format_review_feedback_message(review_output: dict) -> str:
    return (
        "Review Agent requested changes. Fix the root cause and resubmit "
        "both files and tests as a full JSON object in the same shape as "
        "before.\n\n"
        f"Diff critique: {json.dumps(review_output.get('diff_critique', []))}\n"
        f"Feedback: {review_output.get('feedback_for_code_agent', '')}"
    )


async def run_pipeline(run_id: str, issue: dict, code_ref: str = "main") -> dict:
    store = get_run_store()
    store.create_run(run_id, {
        "run_id": run_id,
        "status": "running",
        "issue_number": issue["issue_number"],
        "issue_title": issue["issue_title"],
        "repo_full_name": issue["repo_full_name"],
    })

    _stage(run_id, f"start: {issue['repo_full_name']}#{issue['issue_number']} "
                 f"{issue['issue_title']!r}")
    try:
        mcp_preflight()

        _stage(run_id, "context: searching the repo")
        context_output = await run_agent_json(
            build_context_agent(), f"context_{run_id}", format_context_message(issue)
        )
        store.write_field(run_id, "context_output", context_output)
        _log(run_id, f"context: done, {len(context_output.get('relevant_files', []))} "
                     "relevant files")

        _stage(run_id, "requirements: parsing the issue into a spec")
        requirements_output = await run_agent_json(
            build_requirements_agent(), f"requirements_{run_id}",
            format_requirements_message(issue, context_output)
        )
        store.write_field(run_id, "requirements_output", requirements_output)
        _log(run_id, "requirements: done")

        _stage(run_id, "design: proposing an approach")
        design_output = await run_agent_json(
            build_design_agent(), f"design_{run_id}",
            format_design_message(issue, context_output, requirements_output)
        )
        store.write_field(run_id, "design_output", design_output)
        _log(run_id, "design: done")

        with tempfile.TemporaryDirectory() as repo_dir:
            clone_repo(issue["repo_full_name"], repo_dir, ref=code_ref)
            _log(run_id, "cloned target repo")

            _stage(run_id, "code: generating implementation and unit tests")
            code_agent = build_code_agent()
            code_runner = InMemoryRunner(agent=code_agent, app_name=f"code_{run_id}")
            code_session = await code_runner.session_service.create_session(
                app_name=f"code_{run_id}", user_id="pipeline"
            )
            first_code_text = await send_turn(
                code_runner, code_session.id,
                format_code_message(issue, requirements_output, design_output)
            )
            code_output, _ = await run_code_self_loop(
                code_runner, code_session.id, first_code_text, repo_dir,
                store=store, run_id=run_id, log_key="code_self_loop_attempts",
            )
            if code_output is None:
                store.write_field(run_id, "status", "failed_code_self_loop")
                _log(run_id, "code: FAILED, self-loop exhausted")
                return store.read_run(run_id)
            store.write_field(run_id, "code_output", code_output)
            _log(run_id, f"code: done, {len(code_output.get('files', []))} files")

            review_output = None
            test_files_output = None
            test_results = None
            for review_attempt in range(1, MAX_REVIEW_LOOPS + 1):
                _stage(run_id, f"review round {review_attempt}/{MAX_REVIEW_LOOPS}")
                code_files = {f["path"]: f["content"] for f in code_output.get("files", [])}

                _log(run_id, "test: writing regression + e2e suites")
                test_agent = build_test_agent()
                test_runner = InMemoryRunner(agent=test_agent, app_name=f"test_{run_id}_{review_attempt}")
                test_session = await test_runner.session_service.create_session(
                    app_name=f"test_{run_id}_{review_attempt}", user_id="pipeline"
                )
                first_test_text = await send_turn(
                    test_runner, test_session.id,
                    format_test_message(issue, requirements_output, design_output, code_output)
                )
                test_files_output, test_results, _ = await run_test_self_loop(
                    test_runner, test_session.id, first_test_text, code_files, repo_dir,
                    store=store, run_id=run_id,
                    log_key=f"test_self_loop_attempts_{review_attempt}",
                )
                if test_files_output is None:
                    store.write_field(run_id, "status", "failed_test_self_loop")
                    _log(run_id, "test: FAILED, self-heal exhausted")
                    return store.read_run(run_id)
                store.write_field(run_id, f"test_output_attempt_{review_attempt}", test_results)
                _log(run_id, "test: suites ran")

                _log(run_id, "review: critiquing the change")
                review_output = await run_agent_json(
                    build_review_agent(), f"review_{run_id}_{review_attempt}",
                    format_review_message(issue, requirements_output, design_output, code_output, test_results)
                )
                store.write_field(run_id, f"review_output_attempt_{review_attempt}", review_output)
                _log(run_id, f"review: verdict {review_output.get('verdict')}")

                if review_output.get("verdict") == "APPROVE":
                    break

                if review_attempt < MAX_REVIEW_LOOPS:
                    _log(run_id, "review: requested changes, routing back to Code Agent")
                    feedback_text = await send_turn(
                        code_runner, code_session.id,
                        format_review_feedback_message(review_output)
                    )
                    code_output, _ = await run_code_self_loop(
                        code_runner, code_session.id, feedback_text, repo_dir,
                        store=store, run_id=run_id,
                        log_key=f"code_self_loop_attempts_after_review_{review_attempt}",
                    )
                    if code_output is None:
                        store.write_field(run_id, "status", "failed_code_self_loop_after_review")
                        _log(run_id, "code: FAILED after review feedback")
                        return store.read_run(run_id)
                    store.write_field(run_id, "code_output", code_output)
                else:
                    store.write_field(run_id, "status", "failed_review_loop_exhausted")
                    _log(run_id, "review: FAILED, loop exhausted without approval")
                    return store.read_run(run_id)

            store.write_field(run_id, "final_review_output", review_output)

            _stage(run_id, "documentor: writing the ADR")
            adr_markdown = await run_agent_once(
                build_documentor_agent(), f"documentor_{run_id}",
                format_documentor_message(
                    issue, requirements_output, design_output, code_output, test_results, review_output
                )
            )
            store.write_field(run_id, "adr_markdown", adr_markdown)
            _log(run_id, "documentor: done")

            _stage(run_id, "deploy: creating branch, commit, and PR")
            deploy_output = await asyncio.to_thread(
                deploy, issue, code_output, test_files_output, adr_markdown
            )
            store.write_field(run_id, "deploy_output", deploy_output)
            store.write_field(run_id, "status", "completed")
            _stage(run_id, f"COMPLETED, opened {deploy_output.get('pr_url')}")

    except Exception as e:
        store.write_field(run_id, "status", "failed")
        store.write_field(run_id, "error", str(e))
        _stage(run_id, f"FAILED: {e}")
        raise

    return store.read_run(run_id)
