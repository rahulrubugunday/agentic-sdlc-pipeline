# Agentic SDLC Pipeline

Label a GitHub issue `agent-ready`. An 8-agent pipeline takes it from
there with no manual steps in between: reads the repo, writes a spec,
proposes a design, implements it, tests it, reviews it, documents it, and
opens a pull request linked back to the original issue.

Built for Google's All Things Agentic hackathon, Taskmaster track (event
driven, autonomous routing across systems).

## How it works

A GitHub webhook fires on the `labeled` event. The receiver verifies
GitHub's HMAC signature, filters for the `agent-ready` label, and hands
off to the agent pipeline. Each agent's output is written to a shared run
record as it completes, so the full history of a run, every intermediate
decision, every test result, is inspectable after the fact.

```mermaid
flowchart TD
    issue["GitHub issue labeled agent-ready"] --> webhook["/webhook/github"]
    webhook --> ctx["Context Agent"]
    ctx --> req["Requirements Agent"]
    req --> design["Design Agent"]
    design --> code["Code Agent"]
    code -- own unit tests fail --> code
    code --> test["Test Agent"]
    test -- broken test file --> test
    test --> review["Review Agent"]
    review -- REQUEST_CHANGES --> code
    review -- APPROVE --> doc["Documentor Agent"]
    doc --> deploy["Deploy Agent"]
    deploy --> pr["Pull request opened, linked to issue"]
```

Three feedback loops keep this from being a straight line:

1. **Code Agent self-loop.** It writes an implementation, writes its own
   unit tests, runs them in a subprocess sandbox, and regenerates on
   failure before ever handing off.
2. **Test Agent self-heal.** Test Agent's regression and end to end
   suites can themselves contain authoring bugs (a syntax error, a bad
   import). Review Agent can only judge test *results*, it has no path to
   send a broken test *file* back to Test Agent, so a collection error is
   caught and fixed at the source before Review Agent ever sees it. A
   genuine failing assertion is left alone, that's real signal Review
   Agent still needs to judge.
3. **Review to Code.** Review Agent critiques the diff and the test
   results together, since a failing test can mean the product code is
   wrong or the test itself is wrong. On `REQUEST_CHANGES` it sends
   specific feedback back to Code Agent, which re-enters its own
   self-loop.

## Tech stack

**In active use:**
- **Google Agent Development Kit (ADK)** — every agent is an ADK
  `LlmAgent`, orchestrated through ADK's runner and session service.
  `McpToolset` (ADK's native MCP integration) is how Context Agent, Test
  Agent, and Deploy Agent reach the GitHub MCP server.
- **Gemini API** — all 8 agents run on `gemini-flash-lite-latest` via a
  free-tier Google AI Studio key. Each agent's model is overridable per
  agent through an env var (e.g. `REVIEW_AGENT_MODEL`).
- **GitHub MCP server** — used for repo search/read (Context, Test
  Agents) and branch/commit/PR creation (Deploy Agent), instead of custom
  GitHub API integration.

**Designed for, not yet deployed** (see Status below):
- **Cloud Run** — the intended host, scales to zero, gives a public
  HTTPS endpoint for the webhook. A `Dockerfile` is ready.
- **Firestore (Native mode)** — the intended shared state store for run
  records across stateless Cloud Run instances.

## Status

The full pipeline is built and has run end to end against a real GitHub
issue, producing a real, reviewed, documented pull request:
[rahulrubugunday/sdlc-agent-demo#9](https://github.com/rahulrubugunday/sdlc-agent-demo/pull/9).

What's still open:
- **No live GCP project yet.** The hackathon's $150 credit coupon was
  rejected on first application and has been resubmitted. Until it
  lands, run state is kept in a local JSON file store
  (`app/pipeline/run_store.py`) with the same read/write interface
  Firestore would have, and nothing is deployed to Cloud Run.
- **Gemini Pro tiering not wired in.** The plan is Pro for Design and
  Review Agent specifically (stronger reasoning for architectural
  tradeoffs and catching subtle bugs), Flash for everything else. Right
  now every agent defaults to the same Flash-Lite model; the per-agent
  override exists but nothing currently sets it.
- **Execution sandbox is a subprocess, not an isolated Cloud Run job.**
  Deliberate scope cut for the timeline, `app/sandbox/executor.py`
  exposes `execute(files, tests) -> results` as the swap point so this
  can move to a real isolated job later without touching callers.

## Running locally

See [SETUP.md](SETUP.md) for the full walkthrough (GCP project, GitHub
webhook, local run). Short version:

```bash
pip install -r requirements.txt
cp .env.example .env   # fill in GOOGLE_API_KEY, GITHUB_WEBHOOK_SECRET
uvicorn app.main:app --reload
```

Each agent also has a standalone runner for testing it in isolation
against fixed fixtures, e.g.:

```bash
GOOGLE_API_KEY=... python3 -m app.agents.run_context_agent
```

## Repo layout

```
app/
  main.py              FastAPI webhook receiver
  agents/              One file per agent, plus a standalone run_*.py
                        tester and fixtures for each
  pipeline/
    orchestrator.py     Wires all 8 agents together, both feedback loops
                         plus the Test Agent self-heal loop
    run_store.py        Shared run state (local JSON, Firestore-shaped)
  sandbox/
    executor.py         execute(files, tests) -> results, the subprocess
                         sandbox boundary
```
