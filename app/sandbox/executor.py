"""Runs a target repo's tests in a throwaway copy, with that repo's own
dependencies and without the pipeline's secrets.

Each distinct set of dependency files gets its own cached virtualenv.

This is NOT a security boundary: the code still runs as your user and can
read files by absolute path or use the network. An isolated job per run is
the real fix, and execute() is where it would plug in.
"""

import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass

CACHE_DIR = os.environ.get("SDLC_CACHE_DIR") or os.path.expanduser("~/.cache/sdlc")
INSTALL_TIMEOUT = 900
TEST_TIMEOUT = 300
MAX_OUTPUT = 20_000
NO_TESTS = 5  # pytest's exit code when it collects nothing


@dataclass
class ExecutionResult:
    returncode: int
    output: str
    failures: frozenset

    @property
    def passed(self) -> bool:
        return self.returncode == 0


def _clean_env(home: str) -> dict:
    return {
        "PATH": os.environ.get("PATH", os.defpath),
        "HOME": home,
        "LANG": "C.UTF-8",
        "PIP_CACHE_DIR": os.path.join(CACHE_DIR, "pip"),
    }


def _dependency_files(repo: str) -> list[str]:
    """.sdlc-requirements.txt lets a repo override what gets installed,
    for example when its frozen requirements are too heavy."""
    for names in ([".sdlc-requirements.txt"], ["requirements.txt", "requirements-dev.txt"],
                  ["pyproject.toml"]):
        found = [n for n in names if os.path.isfile(os.path.join(repo, n))]
        if found:
            return found
    return []


def _python_for(repo: str, home: str) -> str:
    files = _dependency_files(repo)
    digest = hashlib.sha256(sys.version.encode())
    for name in files:
        with open(os.path.join(repo, name), "rb") as f:
            digest.update(name.encode() + f.read())
    venv = os.path.join(CACHE_DIR, "venvs", digest.hexdigest()[:16])
    python = os.path.join(venv, "bin", "python")
    ready = os.path.join(venv, ".ready")
    if os.path.isfile(ready):
        return python

    shutil.rmtree(venv, ignore_errors=True)
    subprocess.run([sys.executable, "-m", "venv", venv], check=True, capture_output=True)
    args = ["pytest"]
    for name in files:
        args += ["."] if name == "pyproject.toml" else ["-r", name]
    proc = subprocess.run(
        [python, "-m", "pip", "install", "--quiet", "--no-input", *args],
        cwd=repo, env=_clean_env(home), capture_output=True, text=True,
        timeout=INSTALL_TIMEOUT,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"Could not install the target repo's dependencies:\n{proc.stderr[-3000:]}"
        )
    open(ready, "w").close()
    return python


class Runner:
    """execute() for one repo, remembering results by exact tree content, so
    an unchanged tree is never tested twice."""

    def __init__(self, repo_dir: str):
        self.repo_dir = repo_dir
        self.runs = 0
        self.hits = 0
        self._cache = {}

    def run(self, ignore=()) -> ExecutionResult:
        from app.tools.workspace import tree_id  # avoids a cycle at import time

        key = (tree_id(self.repo_dir), frozenset(ignore))
        if key in self._cache:
            self.hits += 1
        else:
            self.runs += 1
            self._cache[key] = execute(self.repo_dir, ignore=ignore)
        return self._cache[key]


def execute(repo_dir: str, timeout: int = TEST_TIMEOUT, ignore=()) -> ExecutionResult:
    """Runs pytest over a copy of repo_dir, skipping the files in `ignore`."""
    with tempfile.TemporaryDirectory() as tmp:
        work, home = os.path.join(tmp, "repo"), os.path.join(tmp, "home")
        os.mkdir(home)
        shutil.copytree(repo_dir, work, symlinks=True, ignore=shutil.ignore_patterns(".git"))
        python = _python_for(work, home)
        env = _clean_env(home)
        # The copy must win over any installed build of the same package.
        env["PYTHONPATH"] = os.pathsep.join([work, os.path.join(work, "src")])
        try:
            proc = subprocess.run(
                [python, "-m", "pytest", "-q", "-rfE", "-p", "no:cacheprovider",
                 # One broken test file must not stop the rest from running.
                 "--continue-on-collection-errors",
                 *(f"--ignore={path}" for path in sorted(ignore))],
                cwd=work, env=env, capture_output=True, text=True, timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            return ExecutionResult(-1, f"Tests timed out after {timeout}s", frozenset())
        output = (proc.stdout + proc.stderr)[-MAX_OUTPUT:]
        failures = re.findall(r"^(?:FAILED|ERROR) (\S+)", proc.stdout, re.MULTILINE)
        return ExecutionResult(proc.returncode, output, frozenset(failures))
