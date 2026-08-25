# Setup

Everything below runs entirely locally, no GCP project required. GCP
(Firestore, Cloud Run) is a later, optional step, see the bottom of this
file.

## Prerequisites

- Python 3.10+
- Docker, running (the GitHub MCP server runs as a container)
- A Gemini API key: https://aistudio.google.com (free tier)
- A GitHub Personal Access Token with `repo` scope, for whichever repo
  you want the pipeline to act on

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

- `http://localhost:8080/healthz` → `{"status":"ok"}`
- `http://localhost:8080/dashboard` → live view of every pipeline run,
  Jenkins-style stage tracker per run. Empty until you run something.

## 3. Run the pipeline against a real issue, no webhook needed

Fastest way to see all 8 agents run end to end:

```bash
python3 -m app.pipeline.run_full_pipeline --repo owner/repo --issue N
```

Open `/dashboard` in a browser while this runs, it polls every 3s and
picks up progress live, since the CLI script and the server both read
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

Expected: `{"run_id":"...","status":"queued"}`, and a new run showing up
on `/dashboard`.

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

Label a real issue `agent-ready` and watch it run on `/dashboard`. This
only stays live while your terminal, server, and tunnel are running,
it's not a permanent deployment, see the Roadmap in README.md for that.

---

## Optional: deploy to GCP (Cloud Run + Firestore)

Skip this section until you have a GCP project with billing enabled.
Everything above works fully without it, this only matters for an
always-on deployment instead of a local server + tunnel.

Note: Firestore alone (Native mode, free Spark tier) can typically be
provisioned through the Firebase console without linking a billing
account at all, that's independent of Cloud Run, which does require
billing to be enabled even to stay within its free tier. If you want to
swap `RUN_STORE_BACKEND=firestore` before Cloud Run is ready, try the
Firebase console route first.

### GCP project and APIs

```bash
gcloud projects create YOUR_PROJECT_ID --name="SDLC Agent"
gcloud config set project YOUR_PROJECT_ID
gcloud billing accounts list
gcloud billing projects link YOUR_PROJECT_ID --billing-account=YOUR_BILLING_ACCOUNT_ID

gcloud services enable \
  run.googleapis.com \
  firestore.googleapis.com \
  cloudbuild.googleapis.com \
  secretmanager.googleapis.com
```

### Firestore (Native mode)

```bash
gcloud firestore databases create --location=us-east1
```

Set in `.env`: `GOOGLE_CLOUD_PROJECT=YOUR_PROJECT_ID`,
`RUN_STORE_BACKEND=firestore`.

### Deploy to Cloud Run

```bash
gcloud run deploy sdlc-agent \
  --source . \
  --region us-east1 \
  --allow-unauthenticated \
  --set-env-vars "GOOGLE_CLOUD_PROJECT=YOUR_PROJECT_ID,RUN_STORE_BACKEND=firestore,GITHUB_WEBHOOK_SECRET=YOUR_SECRET"
```

(Prefer Secret Manager over a plain env var for the webhook secret in
anything beyond a hackathon demo:
`echo -n "YOUR_SECRET" | gcloud secrets create github-webhook-secret --data-file=-`,
then `--set-secrets GITHUB_WEBHOOK_SECRET=github-webhook-secret:latest`.)

### Grant the Cloud Run service account Firestore access

```bash
gcloud run services describe sdlc-agent --region us-east1 --format="value(spec.template.spec.serviceAccountName)"
gcloud projects add-iam-policy-binding YOUR_PROJECT_ID \
  --member="serviceAccount:YOUR_SA@developer.gserviceaccount.com" \
  --role="roles/datastore.user"
```

Then register the webhook (step 5 above) pointing at the Cloud Run URL
instead of a tunnel.
