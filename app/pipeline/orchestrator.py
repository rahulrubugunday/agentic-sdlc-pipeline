"""One run: clone, baseline tests, then up to MAX_ROUNDS of
code -> verify -> review, then open the pull request.

Verification is plain code. A change passes only if it includes a test
and causes no test failure that the untouched repo did not already have.
"""

import asyncio
import json
import os
import re
import time
import tempfile

from google.adk.agents.invocation_context import LlmCallsLimitExceededError

from app import logs
from app.agents.coder import build_coder
from app.agents.common import Conversation
from app.agents.reviewer import Review, build_reviewer
from app.agents.writer import build_writer
from app.config import github_token
from app.pipeline.deployer import publish
from app.pipeline.run_store import get_run_store
from app.sandbox.executor import NO_TESTS, ExecutionResult, Runner
from app.tools import workspace

MAX_ROUNDS = 3
MAX_CODER_CALLS = 40
# Keeps the run document under Firestore's 1 MiB limit.
MAX_STORED = 100_000


def find_problem(before: ExecutionResult, after: ExecutionResult, changed: list[str]) -> str | None:
    if not changed:
        return "You changed no files."
    if not any("test" in os.path.basename(p) for p in changed):
        return "You added or updated no test file."
    if after.returncode == 0:
        return None
    broken = sorted(f for f in after.failures if f.split("::")[0] in changed)
    if broken:
        return f"Tests you added or changed fail: {', '.join(broken)}\n\n{after.output}"
    if after.returncode == NO_TESTS:
        return "pytest collected no tests."
    # Failures that already existed before the change are not the coder's. A
    # file that could not load before has unknown results, so all of it counts.
    unloadable = {f for f in before.failures if "::" not in f}
    new_failures = {
        f for f in after.failures - before.failures if f.split("::")[0] not in unloadable
    }
    if after.returncode == 1 and after.failures and not new_failures:
        return None
    new = ", ".join(sorted(new_failures))
    return f"Tests fail. New failures: {new or 'see output'}\n\n{after.output}"


def find_removals(diff: str) -> str | None:
    """Rejects a diff that drops a dependency or an existing assertion.
    Version bumps and moved or reindented lines are fine."""
    removed, added, path = {}, {}, ""
    for line in diff.splitlines():
        if line.startswith("diff --git "):
            path = line.split(" b/")[-1]
        elif line.startswith(("+++", "---")):
            continue
        elif line.startswith(("+", "-")):
            text = line[1:].strip()
            name = os.path.basename(path)
            if name.startswith("requirements") and name.endswith(".txt"):
                if not text or text.startswith("#"):
                    continue
                key = re.split(r"[=<>~!\[;@ ]", text)[0].lower().replace("_", "-")
            elif "test" in name and text.startswith(("assert", "self.assert")):
                key = text
            else:
                continue
            (added if line[0] == "+" else removed).setdefault(path, set()).add(key)
    lost = [f"{p}: {k}" for p, keys in removed.items() for k in sorted(keys - added.get(p, set()))]
    if lost:
        return "Restore these removed dependencies or assertions:\n" + "\n".join(lost)
    return None


def review_message(issue: dict, repo_dir: str, test_output: str) -> str:
    """Everything the reviewer usually goes looking for, up front."""
    files = workspace.git(["ls-files"], cwd=repo_dir).splitlines()[:workspace.MAX_LISTED]
    changed = []
    for path in workspace.changed_files(repo_dir):
        full = workspace.resolve(repo_dir, path)
        if os.path.isfile(full):
            with open(full, errors="replace") as f:
                changed.append(f"--- {path} after the change ---\n{f.read()[:8000]}")
    return "\n\n".join([
        _issue_text(issue),
        "--- Files in the repository ---\n" + "\n".join(files),
        "--- Diff ---\n" + workspace.diff(repo_dir),
        *changed,
        "--- Test output ---\n" + test_output,
    ])


def _issue_text(issue: dict) -> str:
    return (
        f"Repository: {issue['repo_full_name']}\n"
        f"Issue #{issue['issue_number']}: {issue['issue_title']}\n\n"
        f"{issue['issue_body']}"
    )


async def run_pipeline(run_id: str, issue: dict, dry_run: bool = False) -> dict:
    store = get_run_store()
    store.create_run(run_id, {
        "run_id": run_id,
        "status": "running",
        "issue_number": issue["issue_number"],
        "issue_title": issue["issue_title"],
        "repo_full_name": issue["repo_full_name"],
    })

    # Cloud Logging filter: textPayload:"[pipeline"
    logger = logs.run_logger(run_id)
    log = logger.info

    stats = {"seconds": {}, "tokens": {}, "tests": {}}
    last = [time.monotonic()]

    def lap(name: str) -> None:
        """Charges the time since the previous lap to a stage."""
        now = time.monotonic()
        stats["seconds"][name] = round(stats["seconds"].get(name, 0) + now - last[0], 1)
        last[0] = now

    def count(name: str, conversation) -> None:
        used = stats["tokens"].setdefault(name, [0, 0])
        used[0] += conversation.tokens[0]
        used[1] += conversation.tokens[1]

    def finish(status: str) -> dict:
        lap("other")
        store.write_field(run_id, "stats", stats)
        log(f"time {stats['seconds']} | tokens in/out {stats['tokens']} | tests {stats['tests']}")
        store.write_field(run_id, "status", status)
        (logger.info if status in ("completed", "dry_run", "no_change") else logger.warning)(status)
        return store.read_run(run_id)

    try:
        token = github_token()
        with tempfile.TemporaryDirectory() as repo_dir:
            log(f"cloning {issue['repo_full_name']}")
            await asyncio.to_thread(workspace.clone, issue["repo_full_name"], repo_dir, token)
            lap("clone")
            runner = Runner(repo_dir)
            log("installing dependencies and running baseline tests")
            before = await asyncio.to_thread(runner.run)
            lap("baseline_tests")
            store.write_field(run_id, "baseline_tests", before.output)

            failing = {f.split("::")[0] for f in before.failures}
            coder = Conversation(
                build_coder(runner, failing), max_llm_calls=MAX_CODER_CALLS, log=logger
            )
            message = _issue_text(issue)
            if before.failures:
                message += (
                    "\n\nThese test files already fail before any change. run_tests "
                    "skips them, leave them alone:\n" + "\n".join(sorted(failing))
                )
            rounds = []
            status = "failed_tests"
            logger.debug("baseline tests:\n%s", before.output)
            for number in range(1, MAX_ROUNDS + 1):
                log(f"round {number}/{MAX_ROUNDS}: coding")
                try:
                    summary = await coder.send(message)
                except LlmCallsLimitExceededError:
                    # Whatever it wrote may still be good, so verify it.
                    logger.warning(f"round {number}: coder hit the call limit")
                    summary = "Stopped at the model call limit."
                count("coder", coder)
                lap("coder")
                # Rewriting a test that already failed is never part of the job.
                restored = workspace.restore(repo_dir, failing)
                if restored:
                    logger.warning(f"round {number}: undid edits to failing tests {restored}")
                changed = workspace.changed_files(repo_dir)
                if not changed and summary.lstrip().startswith("NO_CHANGE"):
                    store.write_field(run_id, "reason", summary)
                    return finish("no_change")
                after = await asyncio.to_thread(runner.run)
                stats["tests"] = {"runs": runner.runs, "cached": runner.hits}
                lap("tests")
                logger.debug("round %d tests:\n%s", number, after.output)
                logger.debug("round %d diff:\n%s", number, workspace.diff(repo_dir))
                problem = find_removals(workspace.diff(repo_dir)) or find_problem(before, after, changed)
                record = {"round": number, "changed": changed, "tests": after.output[-5000:],
                          "diff": workspace.diff(repo_dir)[:MAX_STORED // MAX_ROUNDS // 2]}
                rounds.append(record)
                if problem:
                    record["problem"] = problem
                    store.write_field(run_id, "rounds", rounds)
                    logger.warning(f"round {number}: not verified, {problem.splitlines()[0]}")
                    status = "failed_tests"
                    message = f"Verification failed, fix it.\n\n{problem}"
                    continue

                store.write_field(run_id, "rounds", rounds)
                log(f"round {number}: tests verified, reviewing")
                reviewer = Conversation(build_reviewer(repo_dir), max_llm_calls=15, log=logger)
                try:
                    review = Review.model_validate_json(await reviewer.send(
                        review_message(issue, repo_dir, after.output)
                    ))
                except LlmCallsLimitExceededError:
                    review = Review(
                        verdict="REQUEST_CHANGES",
                        feedback="The review did not finish. Recheck the diff against the issue.",
                    )
                count("reviewer", reviewer)
                lap("review")
                record["review"] = review.model_dump()
                store.write_field(run_id, "rounds", rounds)
                log(f"round {number}: {review.verdict}")
                if review.verdict == "APPROVE":
                    break
                status = "failed_review"
                message = f"The reviewer requested changes.\n\n{review.feedback}"
            else:
                return finish(status)

            diff = workspace.diff(repo_dir)
            store.write_field(run_id, "diff", diff[:MAX_STORED])
            log("writing the pull request description")
            writer = Conversation(build_writer())
            body = await writer.send(
                f"{_issue_text(issue)}\n\n--- Engineer's summary ---\n{summary}\n\n"
                f"--- Review ---\n{json.dumps(review.model_dump())}\n\n"
                f"--- Test output ---\n{after.output}\n\n--- Diff ---\n{diff[:MAX_STORED]}"
            )
            store.write_field(run_id, "pr_body", body)
            count("writer", writer)
            lap("writer")

            if dry_run:
                return finish("dry_run")
            log("pushing branch and opening the pull request")
            result = await asyncio.to_thread(publish, repo_dir, issue, body, run_id, token)
            store.write_field(run_id, "deploy_output", result)
            lap("publish")
            log(f"opened {result['pr_url']}")
            return finish("completed")
    except Exception as e:
        logger.exception("run failed")
        store.write_field(run_id, "error", str(e))
        finish("failed")
        raise
    finally:
        logs.close(logger)
