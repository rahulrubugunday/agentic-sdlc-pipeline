#!/usr/bin/env bash
# Scaffolds the two local env files SETUP.md needs, generating the
# webhook secret so you don't have to run that command by hand. Safe to
# re-run, never overwrites a file that already exists.
set -euo pipefail
cd "$(dirname "$0")/.."

missing=()

if ! command -v python3 >/dev/null 2>&1; then
  missing+=("python3")
fi
if ! command -v docker >/dev/null 2>&1; then
  missing+=("docker (needed for the GitHub MCP server)")
fi
if [ ${#missing[@]} -gt 0 ]; then
  echo "Missing prerequisites:"
  for m in "${missing[@]}"; do echo "  - $m"; done
  echo "Install these first, see SETUP.md prerequisites."
  exit 1
fi

WEBHOOK_SECRET=$(python3 -c "import secrets; print(secrets.token_hex(32))")

if [ -f .env ]; then
  echo ".env already exists, leaving it as-is."
else
  cp .env.example .env
  # macOS and GNU sed differ on -i syntax, this works on both.
  sed -i.bak "s/your_webhook_secret_here/${WEBHOOK_SECRET}/" .env && rm -f .env.bak
  echo "Created .env with a generated GITHUB_WEBHOOK_SECRET."
  echo "  -> still needs: GOOGLE_API_KEY (https://aistudio.google.com)"
fi

if [ -f .github-mcp.env ]; then
  echo ".github-mcp.env already exists, leaving it as-is."
else
  cp .github-mcp.env.example .github-mcp.env
  echo "Created .github-mcp.env."
  echo "  -> still needs: GITHUB_PERSONAL_ACCESS_TOKEN (repo scope)"
fi

echo ""
echo "Next: fill in the two values above, then:"
echo "  uvicorn app.main:app --reload --port 8080"
echo "  open http://localhost:8080/dashboard"
