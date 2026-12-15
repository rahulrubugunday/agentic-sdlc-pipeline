"""Loads local env files before any other app module reads os.environ."""

import os

from dotenv import load_dotenv

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# .github-mcp.env is the old location of the token, still read so an
# existing checkout keeps working. Real env vars always win.
for _name in (".env", ".github-mcp.env"):
    load_dotenv(os.path.join(ROOT, _name))
