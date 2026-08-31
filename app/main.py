import hashlib
import hmac
import os
import uuid
from datetime import datetime, timezone

from dotenv import load_dotenv
from fastapi import BackgroundTasks, FastAPI, HTTPException, Request

from app.pipeline.orchestrator import run_pipeline
from app.pipeline.run_store import get_run_store

load_dotenv()

app = FastAPI()

WEBHOOK_SECRET = os.environ["GITHUB_WEBHOOK_SECRET"]

# GitHub sometimes delivers the same `labeled` event 2-3 times within a
# second. Without this, each delivery starts its own pipeline run and
# they contend (shared Gemini quota, concurrent MCP subprocess spawns).
# In-process only: the burst lands on one Cloud Run instance, and a
# process restart clearing the set is harmless.
_active_issue_runs: set[tuple[str, int]] = set()


async def _run_pipeline_tracked(run_id: str, issue: dict, key: tuple[str, int]) -> None:
    try:
        await run_pipeline(run_id, issue)
    finally:
        _active_issue_runs.discard(key)


def verify_signature(payload: bytes, sig_header: str) -> bool:
    if not sig_header or not sig_header.startswith("sha256="):
        return False
    expected = hmac.new(WEBHOOK_SECRET.encode(), payload, hashlib.sha256).hexdigest()
    return hmac.compare_digest(f"sha256={expected}", sig_header)


# Cloud Run's frontend edge-cached a 404 for /healthz during the first
# deploy's propagation window and never let go, so also answer on / and
# /health. All three are the same liveness check.
@app.get("/")
@app.get("/health")
@app.get("/healthz")
async def healthz():
    return {"status": "ok"}


@app.post("/webhook/github")
async def github_webhook(request: Request, background_tasks: BackgroundTasks):
    payload_bytes = await request.body()

    sig = request.headers.get("X-Hub-Signature-256", "")
    if not verify_signature(payload_bytes, sig):
        raise HTTPException(status_code=401, detail="invalid signature")

    event = request.headers.get("X-GitHub-Event", "")
    if event != "issues":
        return {"ignored": True, "reason": "not an issues event"}

    body = await request.json()

    if body.get("action") != "labeled":
        return {"ignored": True, "reason": "action is not labeled"}

    label_name = body.get("label", {}).get("name", "")
    if label_name != "agent-ready":
        return {"ignored": True, "reason": f"label is not agent-ready, got {label_name!r}"}

    issue_body = body["issue"]
    repo = body["repository"]

    dedupe_key = (repo["full_name"], issue_body["number"])
    if dedupe_key in _active_issue_runs:
        return {"ignored": True, "reason": "a run for this issue is already in progress"}

    run_id = uuid.uuid4().hex
    store = get_run_store()
    store.create_run(run_id, {
        "run_id": run_id,
        "status": "queued",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "issue_number": issue_body["number"],
        "issue_title": issue_body["title"],
        "issue_body": issue_body.get("body", ""),
        "issue_url": issue_body["html_url"],
        "repo_full_name": repo["full_name"],
        "repo_clone_url": repo["clone_url"],
    })

    # run_pipeline overwrites this doc with its own create_run call as soon as
    # the background task starts, this initial write just makes the run
    # immediately visible via GET /runs/{run_id} instead of 404ing in the gap
    # before the background task picks it up.
    issue = {
        "issue_number": issue_body["number"],
        "issue_title": issue_body["title"],
        "issue_body": issue_body.get("body", ""),
        "issue_url": issue_body["html_url"],
        "repo_full_name": repo["full_name"],
        "repo_clone_url": repo["clone_url"],
    }
    _active_issue_runs.add(dedupe_key)
    background_tasks.add_task(_run_pipeline_tracked, run_id, issue, dedupe_key)

    return {"run_id": run_id, "status": "queued"}


@app.get("/runs/{run_id}")
async def get_run(run_id: str):
    store = get_run_store()
    try:
        doc = store.read_run(run_id)
    except FileNotFoundError:
        doc = None
    if doc is None:
        raise HTTPException(status_code=404, detail="run not found")
    return doc
