"""Logging for pipeline runs.

The console shows SDLC_LOG_LEVEL (default INFO). A local run also writes
everything, down to tool results and model prompts, to .run_store/<id>.log,
because a failed run is the one you most want the detail of. Those files can
hold issue text and repo code, so they stay local and ignored by git. Tokens
and environment values are never logged.
"""

import logging
import os
import sys

from app.pipeline.run_store import LOCAL_STORE_DIR

LOG_DIR = LOCAL_STORE_DIR
FORMAT = "%(asctime)s %(levelname)-5s [pipeline %(run)s] %(message)s"
QUIET = ("google_adk", "google_genai", "google.adk", "httpx", "httpcore", "urllib3")


class _RunId(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.run = record.name.rsplit(".", 1)[-1]
        return True


def _handler(handler: logging.Handler, level: int) -> logging.Handler:
    handler.setLevel(level)
    handler.setFormatter(logging.Formatter(FORMAT, "%H:%M:%S"))
    handler.addFilter(_RunId())
    return handler


def setup() -> None:
    root = logging.getLogger("sdlc")
    if root.handlers:
        return
    level = getattr(logging, os.environ.get("SDLC_LOG_LEVEL", "INFO").upper(), logging.INFO)
    root.setLevel(logging.DEBUG)
    root.propagate = False
    root.addHandler(_handler(logging.StreamHandler(sys.stdout), level if isinstance(level, int) else logging.INFO))
    for name in QUIET:
        logging.getLogger(name).setLevel(logging.WARNING)


def log_path(run_id: str) -> str:
    return os.path.join(LOG_DIR, f"{run_id}.log")


def run_logger(run_id: str) -> logging.Logger:
    setup()
    logger = logging.getLogger("sdlc." + run_id[-8:])
    if os.environ.get("RUN_STORE_BACKEND", "local") == "local":
        os.makedirs(LOG_DIR, exist_ok=True)
        path = log_path(run_id)
        logger.addHandler(_handler(logging.FileHandler(path), logging.DEBUG))
        os.chmod(path, 0o600)
    return logger


def close(logger: logging.Logger) -> None:
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()
