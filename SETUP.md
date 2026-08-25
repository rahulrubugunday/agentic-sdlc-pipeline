# Phase 1 Setup

Run these commands in order. Each step must succeed before moving to the next.

## 1. GCP project

```bash
# Create the project (pick a unique ID, e.g. sdlc-agent-YOURNAME)
gcloud projects create YOUR_PROJECT_ID --name="SDLC Agent"

# Set it as the active project
gcloud config set project YOUR_PROJECT_ID

# Link a billing account (required for Cloud Run and Firestore)
# List your billing accounts first:
gcloud billing accounts list
# Then link:
gcloud billing projects link YOUR_PROJECT_ID --billing-account=YOUR_BILLING_ACCOUNT_ID
```

## 2. Enable required APIs

```bash
gcloud services enable \
  run.googleapis.com \
  firestore.googleapis.com \
  cloudbuild.googleapis.com \
  secretmanager.googleapis.com
```

## 3. Create Firestore (Native mode)

```bash
gcloud firestore databases create --location=us-east1
```

Verify in the Cloud Console: Firestore > Data > you should see an empty database.

## 4. Generate webhook secret

```bash
python3 -c "import secrets; print(secrets.token_hex(32))"
```

Copy the output. This is your `GITHUB_WEBHOOK_SECRET`.

## 5. Create local .env

```bash
cp .env.example .env
# Edit .env and fill in:
#   GITHUB_WEBHOOK_SECRET=<value from step 4>
#   GOOGLE_CLOUD_PROJECT=YOUR_PROJECT_ID
```

## 6. Test locally

```bash
pip install -r requirements.txt

uvicorn app.main:app --reload --port 8080
# Visit http://localhost:8080/healthz — should return {"status":"ok"}
```

In a second terminal, send a test webhook payload:

```bash
SECRET=<your_webhook_secret>
PAYLOAD='{"action":"labeled","label":{"name":"agent-ready"},"issue":{"number":1,"title":"Test issue","body":"body","html_url":"https://github.com/test/repo/issues/1"},"repository":{"full_name":"test/repo","clone_url":"https://github.com/test/repo.git"}}'

SIG=$(echo -n "$PAYLOAD" | openssl dgst -sha256 -hmac "$SECRET" | awk '{print "sha256="$2}')

curl -X POST http://localhost:8080/webhook/github \
  -H "Content-Type: application/json" \
  -H "X-GitHub-Event: issues" \
  -H "X-Hub-Signature-256: $SIG" \
  -d "$PAYLOAD"
```

Expected response: `{"run_id":"...","status":"queued"}`

Check Firestore in the console to confirm the document was written.

## 7. Deploy to Cloud Run

```bash
gcloud run deploy sdlc-agent \
  --source . \
  --region us-east1 \
  --allow-unauthenticated \
  --set-env-vars GOOGLE_CLOUD_PROJECT=YOUR_PROJECT_ID \
  --set-secrets GITHUB_WEBHOOK_SECRET=github-webhook-secret:latest
```

Note: the command above uses Secret Manager for the webhook secret. Either create the secret first:

```bash
echo -n "YOUR_SECRET" | gcloud secrets create github-webhook-secret --data-file=-
```

Or pass the secret directly as an env var (less secure, fine for hackathon):

```bash
gcloud run deploy sdlc-agent \
  --source . \
  --region us-east1 \
  --allow-unauthenticated \
  --set-env-vars "GOOGLE_CLOUD_PROJECT=YOUR_PROJECT_ID,GITHUB_WEBHOOK_SECRET=YOUR_SECRET"
```

Copy the Cloud Run service URL from the output (https://sdlc-agent-xxxx-ue.a.run.app).

## 8. Grant Cloud Run access to Firestore

```bash
# Get the Cloud Run service account
gcloud run services describe sdlc-agent --region us-east1 --format="value(spec.template.spec.serviceAccountName)"

# Grant Firestore access (if not already via default compute SA)
gcloud projects add-iam-policy-binding YOUR_PROJECT_ID \
  --member="serviceAccount:YOUR_SA@developer.gserviceaccount.com" \
  --role="roles/datastore.user"
```

## 9. Register the GitHub webhook

On the target GitHub repository:
Settings > Webhooks > Add webhook

- Payload URL: `https://YOUR_CLOUD_RUN_URL/webhook/github`
- Content type: `application/json`
- Secret: your `GITHUB_WEBHOOK_SECRET`
- Events: select "Issues" only

## 10. End-to-end verification

1. Open the target GitHub repo
2. Open any issue (or create one)
3. Add the label `agent-ready`
4. Check Cloud Run logs: `gcloud run logs read --service sdlc-agent --region us-east1`
5. Check Firestore: a new document should appear in `pipeline_runs` with `status: queued`

Phase 1 is complete when step 10 works end to end.
