"""Command line entry point.

    sdlc run owner/repo#12 [--dry-run]
    sdlc serve
"""

import argparse
import asyncio
import logging
import re
import sys
import uuid
import warnings

from app.config import check_model_credentials, github_token


def parse_target(target: str) -> tuple[str, int]:
    match = re.fullmatch(r"([\w.-]+/[\w.-]+)#(\d+)", target)
    if not match:
        raise RuntimeError(f"Expected owner/repo#number, got {target!r}")
    return match[1], int(match[2])


def _run(target: str, dry_run: bool) -> int:
    from app.pipeline.deployer import fetch_issue
    from app.pipeline.orchestrator import run_pipeline

    repo, number = parse_target(target)
    check_model_credentials()
    issue = fetch_issue(repo, number, github_token())
    run_id = f"local-{uuid.uuid4().hex[:8]}"
    live = sys.stdout.isatty()
    if live:
        # Library warnings would push the checklist out of place.
        warnings.filterwarnings("ignore", message=r".*\[EXPERIMENTAL\]")
        logging.getLogger("google_genai").setLevel(logging.ERROR)
    result = asyncio.run(run_pipeline(run_id, issue, dry_run=dry_run, live=live))

    status = result["status"]
    if status == "completed":
        print(result["deploy_output"]["pr_url"])
    elif status == "dry_run":
        print(result["diff"])
        print(result["pr_body"])
    elif status == "no_change":
        print(result["reason"])
    print(f"Run {result['run_id']}: {status}")
    return 0 if status in ("completed", "dry_run", "no_change") else 1


def main() -> None:
    parser = argparse.ArgumentParser(prog="sdlc")
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="resolve one issue")
    run.add_argument("target", help="owner/repo#number")
    run.add_argument("--dry-run", action="store_true", help="print the diff, push nothing")
    serve = commands.add_parser("serve", help="start the webhook server")
    serve.add_argument("--port", type=int, default=8080)
    args = parser.parse_args()

    try:
        if args.command == "run":
            sys.exit(_run(args.target, args.dry_run))
        import uvicorn
        uvicorn.run("app.main:app", port=args.port)
    except RuntimeError as e:
        sys.exit(f"Error: {e}")


if __name__ == "__main__":
    main()
