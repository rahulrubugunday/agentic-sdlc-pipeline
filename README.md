# Agentic SDLC Pipeline

Turns a GitHub issue into a tested, reviewed, documented pull request.

```bash
pip install -e .
cp .env.example .env        # add your model key
sdlc run owner/repo#12
```

Full instructions, including the webhook and Cloud Run, are in [SETUP.md](SETUP.md).

## How it works

```mermaid
flowchart TD
    issue["GitHub issue"] --> base["Clone and run existing tests"]
    base --> code["Coder agent: explore, edit, test"]
    code --> verify{"Tests added and nothing newly broken?"}
    verify -- no --> code
    verify -- yes --> review["Reviewer agent: issue, diff, test output"]
    review -- REQUEST_CHANGES --> code
    review -- APPROVE --> pr["Write description, open pull request"]
```

1. Agents do the judgment work: coding, review, the PR description.
2. Plain code does everything predictable: cloning, verification, git, GitHub.
3. A run gets up to 3 rounds. If none is approved, no PR is opened.
4. If the repo already does what the issue asks, the run says so and stops.

Built with Google ADK and Gemini 3.5, with Cloud Run and Firestore as the
cloud deployment target.

## Layout

```
app/
  cli.py          sdlc run, sdlc serve
  main.py         webhook receiver
  agents/         coder, reviewer, writer
  tools/          clone, diff and the file tools agents use
  sandbox/        runs the target repo's tests
  pipeline/       orchestrator, PR publishing, run state
tests/            offline tests for the pipeline itself
```

## Known limitations

1. The sandbox is not a security boundary. Secrets are removed from the
   environment, but generated code and installed packages run as your user
   and can read your files. Only run issues you trust.
2. Only Python repos with pytest.
3. Changing the target repo's dependency files rebuilds its environment
   from scratch, which is slow for heavy stacks.
4. Runs live inside the web server process, so a restart loses them.
5. Success rate has not been measured on a set of issues yet.

## Example pull requests

Opened by the earlier seven agent version of this pipeline:

1. [Theme toggle](https://github.com/rahulrubugunday/agentic-job-tracker/pull/8)
2. [Resume upload and parsing](https://github.com/rahulrubugunday/agentic-job-tracker/pull/10)
3. [UI header](https://github.com/rahulrubugunday/agentic-job-tracker/pull/12)
