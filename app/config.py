import os
import shutil
import subprocess


def github_token() -> str:
    token = os.environ.get("GITHUB_PERSONAL_ACCESS_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if token:
        return token.strip()
    if shutil.which("gh"):
        proc = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True)
        if proc.returncode == 0 and proc.stdout.strip():
            return proc.stdout.strip()
    raise RuntimeError(
        "No GitHub token. Set GITHUB_PERSONAL_ACCESS_TOKEN in .env or run `gh auth login`."
    )


def check_model_credentials() -> None:
    if os.environ.get("GOOGLE_GENAI_USE_VERTEXAI", "").upper() == "TRUE":
        return
    if not os.environ.get("GOOGLE_API_KEY"):
        raise RuntimeError(
            "No model credentials. Set GOOGLE_API_KEY in .env, or set "
            "GOOGLE_GENAI_USE_VERTEXAI=TRUE to use Vertex AI."
        )
