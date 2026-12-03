"""Phase 3 end-to-end test: runs the real orchestrator (all 8 agents,
both feedback loops, RunStore persistence) against a real GitHub issue,
no fixtures, no manual per-agent invocation.

Usage:
    GOOGLE_API_KEY=... python3 -m app.pipeline.run_full_pipeline \\
        --repo rahulrubugunday/sdlc-agent-demo --issue 3
"""

import argparse
import asyncio
import json
import os
import sys
import uuid

import requests
from dotenv import load_dotenv

from app.agents.github_mcp import load_github_pat
from app.pipeline.orchestrator import run_pipeline
from app.pipeline.run_store import get_run_store

load_dotenv()


async def fetch_issue(repo_full_name: str, issue_number: int) -> dict:
    pat = load_github_pat()
    resp = requests.get(
        f"https://api.github.com/repos/{repo_full_name}/issues/{issue_number}",
        headers={"Authorization": f"Bearer {pat}", "Accept": "application/vnd.github+json"},
        timeout=15,
    )
    resp.raise_for_status()
    data = resp.json()
    return {
        "issue_number": issue_number,
        "issue_title": data["title"],
        "issue_body": data.get("body", "") or "",
        "issue_url": data["html_url"],
        "repo_full_name": repo_full_name,
        "repo_clone_url": f"https://github.com/{repo_full_name}.git",
    }


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", required=True, help="owner/repo")
    parser.add_argument("--issue", required=True, type=int)
    args = parser.parse_args()

    use_vertex = os.environ.get("GOOGLE_GENAI_USE_VERTEXAI", "").upper() == "TRUE"
    if not use_vertex and not os.environ.get("GOOGLE_API_KEY"):
        print(
            "GOOGLE_API_KEY is not set. Get a free key from https://aistudio.google.com "
            "and export it before running this script.",
            file=sys.stderr,
        )
        sys.exit(1)

    issue = await fetch_issue(args.repo, args.issue)
    run_id = f"local-{uuid.uuid4().hex[:8]}"
    print(f"Starting pipeline run {run_id} for {args.repo}#{args.issue}: {issue['issue_title']}")

    result = await run_pipeline(run_id, issue)

    print(f"\n=== Run {run_id} final status: {result.get('status')} ===")
    if result.get("status") == "completed":
        print(f"PR: {result.get('deploy_output', {}).get('pr_url')}")
    else:
        print(json.dumps(result, indent=2)[:3000])

    store = get_run_store()
    print(f"\nFull run state persisted via {type(store).__name__} under run_id {run_id}")


if __name__ == "__main__":
    asyncio.run(main())
