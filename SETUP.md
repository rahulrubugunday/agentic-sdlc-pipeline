# Setup

## Run locally

Needs Python 3.10 or newer and git.

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e .
cp .env.example .env
```

In `.env`, set `GOOGLE_API_KEY` from https://aistudio.google.com. For GitHub,
either run `gh auth login` or set `GITHUB_PERSONAL_ACCESS_TOKEN` with
Contents and Pull requests write on the target repo.

```bash
sdlc run owner/repo#12 --dry-run   # prints the diff, pushes nothing
sdlc run owner/repo#12             # opens a pull request
```

The AI Studio free tier has a low rate limit, so runs may be slow or fail.
Vertex AI avoids this (see the variables in `.env.example`).

The first run on a repo installs its dependencies into `~/.cache/sdlc`,
which can take several minutes and gigabytes. If its `requirements.txt` is
too heavy, commit a smaller `.sdlc-requirements.txt` to that repo.

## Webhook

Set `GITHUB_WEBHOOK_SECRET` in `.env`, then:

```bash
sdlc serve
ngrok http 8080
```

On the target repo, open Settings, Webhooks, Add webhook. Use
`https://<your url>/webhook/github`, content type `application/json`, your
secret, and the Issues event only. Labelling an issue `agent-ready` starts a
run. Check it at `/runs/{run_id}`.

## Cloud Run

Enable the Run, Firestore, Cloud Build, Artifact Registry and Vertex AI
APIs, create a Firestore database in Native mode, and give the runtime
service account `roles/datastore.user` and `roles/aiplatform.user`.

Put these in an env file outside the repo: `GOOGLE_CLOUD_PROJECT`,
`GOOGLE_GENAI_USE_VERTEXAI=TRUE`, `GOOGLE_CLOUD_LOCATION=global`,
`RUN_STORE_BACKEND=firestore`, `GITHUB_WEBHOOK_SECRET`,
`GITHUB_PERSONAL_ACCESS_TOKEN`.

```bash
gcloud run deploy sdlc-agent --source . --region us-east1 \
  --allow-unauthenticated --no-cpu-throttling \
  --cpu=2 --memory=8Gi --timeout=3600 --max-instances=1 \
  --env-vars-file=/path/outside/repo/env.yaml
```

Cloud Run's disk is in memory, so a heavy target repo may not fit. This
deployment has not been tested since the simplification.

## Logs

The console shows one line per stage and tool call. Set
`SDLC_LOG_LEVEL=DEBUG` to see everything on the console too. Every local run
also writes a full log, including tool results, test output and model
prompts, to `.run_store/<run id>.log`. These files can contain repo code and
issue text, so keep them private. The path is printed when a run ends.

## Test the pipeline itself

```bash
pytest
```
