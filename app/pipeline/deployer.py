"""GitHub calls made by plain code: read an issue, push a branch, open a PR.

No model is involved, so each call either succeeds or raises.
"""

import json
import re
import urllib.error
import urllib.request

from app.tools.workspace import auth_url, git

_API = "https://api.github.com"


def _api(method: str, path: str, token: str, body: dict | None = None) -> dict:
    req = urllib.request.Request(
        f"{_API}{path}",
        data=json.dumps(body).encode() if body is not None else None,
        method=method,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "User-Agent": "sdlc-agent",
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")
        raise RuntimeError(f"GitHub API {method} {path} -> {e.code}: {detail}") from e


def fetch_issue(repo: str, number: int, token: str) -> dict:
    data = _api("GET", f"/repos/{repo}/issues/{number}", token)
    return {
        "issue_number": number,
        "issue_title": data["title"],
        "issue_body": data.get("body") or "",
        "repo_full_name": repo,
    }


def publish(repo_dir: str, issue: dict, body: str, run_id: str, token: str) -> dict:
    """Commits the workspace's changes to a new branch and opens a PR."""
    repo, number, title = issue["repo_full_name"], issue["issue_number"], issue["issue_title"]
    base = git(["rev-parse", "--abbrev-ref", "HEAD"], cwd=repo_dir).strip()
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:40].strip("-") or "change"
    branch = f"fix/issue-{number}-{slug}-{run_id[-6:]}"

    git(["checkout", "-b", branch], cwd=repo_dir)
    git(["add", "-A"], cwd=repo_dir)
    git([
        "-c", "user.email=agent@sdlc.local", "-c", "user.name=SDLC Agent",
        "commit", "-m", f"Fix #{number}: {title}",
    ], cwd=repo_dir)
    git(["push", auth_url(repo, token), branch], cwd=repo_dir)

    pr = _api("POST", f"/repos/{repo}/pulls", token, {
        "title": f"Fix #{number}: {title}",
        "head": branch,
        "base": base,
        "body": f"{body}\n\nCloses #{number}\n",
    })
    return {"branch": branch, "pr_url": pr["html_url"], "pr_number": pr["number"]}
