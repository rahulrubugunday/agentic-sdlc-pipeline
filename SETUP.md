# Setup

Everything below runs entirely locally, no GCP project required. GCP
(Firestore, Cloud Run) is a later, optional step, see the bottom of this
file.

## Prerequisites

- Python 3.10+
- A Gemini API key: https://aistudio.google.com (free tier)
- A GitHub Personal Access Token with `repo` scope, for whichever repo
  you want the pipeline to act on
- Docker running is optional. The agents that read the repo talk to the
  GitHub MCP server through a `github-mcp-server` binary if one is on
  PATH, else they fall back to `docker run ghcr.io/github/github-mcp-server`.
  So a fresh clone with Docker running works with no extra install. The
  Cloud Run image bakes the binary in and needs no Docker at runtime.

## 1. Install and configure

```bash
pip install -r requirements.txt
./scripts/setup.sh
```

`scripts/setup.sh` creates `.env` and `.github-mcp.env` from their
templates and generates a webhook secret for you. It will tell you which
two values still need filling in by hand:

- `.env` → `GOOGLE_API_KEY` (from aistudio.google.com)
- `.github-mcp.env` → `GITHUB_PERSONAL_ACCESS_TOKEN`

(You can do this by hand instead: `cp .env.example .env`, `cp
.github-mcp.env.example .github-mcp.env`, generate a secret with
`python3 -c "import secrets; print(secrets.token_hex(32))"`.)

## 2. Start the server

```bash
uvicorn app.main:app --reload --port 8080
```

`http://localhost:8080/healthz` → `{"status":"ok"}`

## 3. Run the pipeline against a real issue, no webhook needed

Fastest way to see all 8 agents run end to end:

```bash
python3 -m app.pipeline.run_full_pipeline --repo owner/repo --issue N
```

It prints the final status and, on success, the opened PR's URL. While
it's running, `GET /runs/{run_id}` on the server (started in step 2)
shows the run's state, since the CLI script and the server both read
the same local run store.

## 4. Test the webhook path locally, simulating a real GitHub delivery

```bash
SECRET=<your GITHUB_WEBHOOK_SECRET from .env>
PAYLOAD='{"action":"labeled","label":{"name":"agent-ready"},"issue":{"number":1,"title":"Test issue","body":"body","html_url":"https://github.com/test/repo/issues/1"},"repository":{"full_name":"test/repo","clone_url":"https://github.com/test/repo.git"}}'
SIG=$(echo -n "$PAYLOAD" | openssl dgst -sha256 -hmac "$SECRET" | awk '{print "sha256="$2}')

curl -X POST http://localhost:8080/webhook/github \
  -H "Content-Type: application/json" \
  -H "X-GitHub-Event: issues" \
  -H "X-Hub-Signature-256: $SIG" \
  -d "$PAYLOAD"
```

Expected: `{"run_id":"...","status":"queued"}`. `GET /runs/{run_id}` with
that ID shows the run progressing as it goes.

## 5. Go live: receive real webhooks from a real GitHub repo

No GCP needed for this either, a tunnel is enough:

```bash
ngrok http 8080
```

Then on the target repo: Settings → Webhooks → Add webhook

- Payload URL: `https://<your-ngrok-url>/webhook/github`
- Content type: `application/json`
- Secret: your `GITHUB_WEBHOOK_SECRET`
- Events: "Issues" only

Label a real issue `agent-ready` and check `GET /runs/{run_id}` to watch
it progress. This only stays live while your terminal, server, and
tunnel are running, it's not a permanent deployment, see the Roadmap in
README.md for that.

---

## Deploy to GCP (Cloud Run + Firestore)

Region `us-east1`, Firestore Native mode,
`RUN_STORE_BACKEND=firestore`. Replace `YOUR_PROJECT_ID`,
`YOUR_PROJECT_NUMBER` and `YOUR_SERVICE_URL` below with your own.

Everything in the local sections above still works without any of this,
it is the always-on alternative to a local server plus tunnel.

### GCP project and APIs

```bash
gcloud projects create YOUR_PROJECT_ID --name="SDLC Agent"
gcloud config set project YOUR_PROJECT_ID
gcloud billing projects link YOUR_PROJECT_ID --billing-account=YOUR_BILLING_ACCOUNT_ID

gcloud services enable \
  run.googleapis.com \
  firestore.googleapis.com \
  cloudbuild.googleapis.com \
  artifactregistry.googleapis.com \
  aiplatform.googleapis.com
```

### Firestore (Native mode)

```bash
gcloud firestore databases create --location=us-east1
```

### Deploy to Cloud Run

The service needs these env vars: `GOOGLE_CLOUD_PROJECT`,
`RUN_STORE_BACKEND=firestore`, `GOOGLE_GENAI_USE_VERTEXAI=TRUE`,
`GOOGLE_CLOUD_LOCATION=global`, `PIPELINE_PACE_SECONDS=0`, plus `GITHUB_WEBHOOK_SECRET`, `GITHUB_PERSONAL_ACCESS_TOKEN`
from `.env` and `.github-mcp.env`. Put them in an `env.yaml` outside the
repo (so it is not in the build upload) and deploy:

```bash
gcloud run deploy sdlc-agent \
  --source . \
  --region us-east1 \
  --allow-unauthenticated \
  --no-cpu-throttling \
  --cpu=1 --memory=4Gi --timeout=3600 --max-instances=3 \
  --env-vars-file=/path/outside/repo/env.yaml
```

`--no-cpu-throttling` keeps CPU allocated after the HTTP response returns
so the background pipeline task can finish. `--source .` builds with the
Dockerfile, which copies the `github-mcp-server` binary out of
`ghcr.io/github/github-mcp-server` and installs `git`.

### Grant the Cloud Run service account Firestore access

```bash
gcloud projects add-iam-policy-binding YOUR_PROJECT_ID \
  --member="serviceAccount:YOUR_PROJECT_NUMBER-compute@developer.gserviceaccount.com" \
  --role="roles/datastore.user" --condition=None
```

The service account also needs permission to call Vertex AI
(`roles/aiplatform.user`).

### Register the webhook

On the target repo: Settings > Webhooks > Add webhook

- Payload URL: `https://YOUR_SERVICE_URL/webhook/github`
- Content type: `application/json`
- Secret: your `GITHUB_WEBHOOK_SECRET`
- Events: "Issues" only
