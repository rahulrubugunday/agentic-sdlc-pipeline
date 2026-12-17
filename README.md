# Agentic SDLC Pipeline

**Point it at a GitHub issue. Get back a pull request with tests.**

One agent writes the change, plain code checks it against your test suite, a
second agent reviews it, and a third writes the description. You do the merge.

```console
$ sdlc run owner/repo#12
✓ Clone
✓ Baseline tests
● Build (round 2 of 3): review
○ Write description
○ Open pull request
```

## What it does with an issue

The issue: `filter_jobs_node` crashes with a `KeyError` if a job is missing a
field. From a dry run, the fix that passed review:

```diff
-        if job["active"] and job["role"] and job["company"]
+        if job.get("active") and job.get("role") and job.get("company")
```

It also added test cases for the malformed jobs.

## Quick start

Needs Python 3.10+, git, a [Gemini API key](https://aistudio.google.com) and
`gh auth login`.

```bash
git clone https://github.com/rahulrubugunday/agentic-sdlc-pipeline.git
cd agentic-sdlc-pipeline
python3 -m venv .venv && source .venv/bin/activate
pip install -e .
cp .env.example .env                 # add your key

sdlc run owner/repo#12 --dry-run     # preview, pushes nothing
sdlc run owner/repo#12               # open the pull request
```

Each command is a fresh run, so the pull request can differ from the preview.
For Vertex AI, tokens and the webhook, see [SETUP.md](SETUP.md).

## How it works

```mermaid
flowchart LR
    issue([Issue]) --> base[Run existing tests]
    base --> code[Coder]
    code --> verify{Verify}
    verify -- fails --> code
    verify -- passes --> review{Reviewer}
    review -- changes requested --> code
    review -- approved --> pr([Pull request])
```

**Verify** is ordinary code, not a model. A change is rejected if it adds no
test, breaks a test that passed before, or removes a dependency or an existing
assertion.

There are at most 3 rounds. If none is approved, no pull request is opened.

## Before you run it

1. **Only use repos and issues you trust.** Generated code and installed
   packages run as your user and can read your files.
2. Target repos must be Python with pytest.
3. The first run on a repo installs its dependencies, which can be slow.
4. The success rate has not been measured yet.

## Project layout

```
app/
  cli.py        sdlc run, sdlc serve
  main.py       webhook receiver
  agents/       coder, reviewer, writer
  pipeline/     orchestrator, progress, publishing, run state
  sandbox/      runs the target repo's tests
  tools/        clone, diff, file tools
tests/          offline tests
```

Built with Google ADK and Gemini.
