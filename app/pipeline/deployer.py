"""Deploy step: create a branch, commit the change, open a PR.

This used to be an ADK agent with GitHub MCP tools. It is plain code now.
The step is mechanical, three git/GitHub operations with no reasoning,
and the MCP subprocess spawned unreliably on Cloud Run: when it failed,
ADK ran the agent with no tools and let the model fabricate an empty PR
result, so the run reported "completed" with no PR. A function either
returns a real PR or raises.

git push uses the PAT-in-URL form, same as orchestrator.clone_repo. The
PR is opened with one REST call.
"""

import json
import os
import re
import subprocess
import tempfile
import urllib.error
import urllib.request

from app.agents.github_mcp import load_github_pat

_API = "https://api.github.com"


def _slug(text: str, limit: int = 40) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return s[:limit].strip("-") or "change"


def _git(args: list[str], cwd: str | None = None) -> None:
    proc = subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True
    )
    if proc.returncode != 0:
        # git writes the useful part (403, "Permission denied", protected
        # branch, ...) to stderr; CalledProcessError's str() drops it.
        redacted = [a if not a.startswith("https://") else "<clone-url>" for a in args]
        raise RuntimeError(
            f"git {' '.join(redacted)} failed ({proc.returncode}): "
            f"{proc.stderr.strip() or proc.stdout.strip()}"
        )


def _api(method: str, path: str, pat: str, body: dict | None = None) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        f"{_API}{path}",
        data=data,
        method=method,
        headers={
            "Authorization": f"Bearer {pat}",
            "Accept": "application/vnd.github+json",
            "User-Agent": "sdlc-agent",
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")
        raise RuntimeError(f"GitHub API {method} {path} -> {e.code}: {detail}") from e


def deploy(issue: dict, code_output: dict, test_files_output: dict | None,
           adr_markdown: str) -> dict:
    """Returns {"branch", "pr_url", "pr_number"}. Raises on any failure."""
    repo = issue["repo_full_name"]
    number = issue["issue_number"]
    title = issue["issue_title"]
    pat = load_github_pat()

    base = _api("GET", f"/repos/{repo}", pat)["default_branch"]
    branch = f"fix/issue-{number}-{_slug(title)}"

    files = {f["path"]: f["content"] for f in code_output.get("files", [])}
    # Code Agent's unit tests are in its own output, Test Agent's two
    # suites are in the other.
    for t in code_output.get("tests", []):
        files[t["path"]] = t["content"]
    for key in ("regression_tests", "e2e_tests"):
        for t in (test_files_output or {}).get(key, []) or []:
            files[t["path"]] = t["content"]
    if not files:
        raise RuntimeError("deploy: no files to commit")

    clone_url = f"https://x-access-token:{pat}@github.com/{repo}.git"
    with tempfile.TemporaryDirectory() as d:
        _git(["clone", "--depth", "1", "--branch", base, clone_url, d])
        _git(["checkout", "-b", branch], cwd=d)
        for rel, content in files.items():
            path = os.path.join(d, rel)
            os.makedirs(os.path.dirname(path) or d, exist_ok=True)
            with open(path, "w") as f:
                f.write(content)
        _git(["add", "-A"], cwd=d)
        _git([
            "-c", "user.email=agent@sdlc.local", "-c", "user.name=SDLC Agent",
            "commit", "-m", f"Fix #{number}: {title}",
        ], cwd=d)
        _git(["push", "-u", "origin", branch], cwd=d)

    pr = _api("POST", f"/repos/{repo}/pulls", pat, {
        "title": f"Fix #{number}: {title}",
        "head": branch,
        "base": base,
        "body": f"{adr_markdown}\n\nCloses #{number}\n",
    })
    return {"branch": branch, "pr_url": pr["html_url"], "pr_number": pr["number"]}
