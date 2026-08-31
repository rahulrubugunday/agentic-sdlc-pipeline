"""Subprocess execution sandbox for running generated code against tests.

Per CLAUDE.md: subprocess is the Phase 2-10 execution boundary, not an
isolated Cloud Run job per run. That's the better production architecture
but is infra plumbing this timeline doesn't have room for. This module is
the swap point: everything upstream calls execute(), so replacing the
subprocess body with a Cloud Run job dispatch later doesn't touch callers.
"""

import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass


PIP_INSTALL_TIMEOUT = 240


@dataclass
class ExecutionResult:
    passed: bool
    returncode: int
    stdout: str
    stderr: str


def _install_requirements(tmp: str) -> ExecutionResult | None:
    """The generated code often imports third-party packages the pipeline
    container does not have (pypdf, requests, ...). If the sandboxed repo
    carries a requirements.txt (the repo's own, plus whatever Code Agent
    added), install it so imports resolve. Returns an ExecutionResult on
    failure, None on success or when there is nothing to install.

    Installs into the container's site-packages, not a per-call venv: one
    pipeline run at a time (webhook dedupe), instances are ephemeral, and
    pip skips already-satisfied packages so repeat calls in a run are
    cheap.
    """
    req = os.path.join(tmp, "requirements.txt")
    if not os.path.isfile(req):
        return None
    proc = subprocess.run(
        ["python3", "-m", "pip", "install", "--quiet", "--no-input", "-r", req],
        capture_output=True, text=True, timeout=PIP_INSTALL_TIMEOUT,
    )
    if proc.returncode != 0:
        return ExecutionResult(
            passed=False, returncode=proc.returncode,
            stdout=proc.stdout, stderr=f"pip install failed:\n{proc.stderr[-2000:]}",
        )
    return None


def execute(
    files: dict[str, str],
    tests: dict[str, str],
    base_dir: str | None = None,
    timeout: int = 60,
) -> ExecutionResult:
    """Writes files and tests into a fresh temp dir (seeded from base_dir if
    given), installs the repo's requirements, and runs pytest against the
    test files there.

    files: relative path -> full file content, the code under test.
    tests: relative path -> full file content, the test files to run.
    base_dir: optional directory to copy in first, e.g. a repo mirror, so
        files/tests can reference modules that weren't themselves changed.
    """
    with tempfile.TemporaryDirectory() as tmp:
        if base_dir and os.path.isdir(base_dir):
            shutil.copytree(base_dir, tmp, dirs_exist_ok=True)

        for rel_path, content in {**files, **tests}.items():
            full_path = os.path.join(tmp, rel_path)
            os.makedirs(os.path.dirname(full_path), exist_ok=True)
            with open(full_path, "w") as f:
                f.write(content)

        try:
            install_failure = _install_requirements(tmp)
        except subprocess.TimeoutExpired:
            return ExecutionResult(
                passed=False, returncode=-1, stdout="",
                stderr=f"pip install timed out after {PIP_INSTALL_TIMEOUT}s",
            )
        if install_failure is not None:
            return install_failure

        test_paths = [os.path.join(tmp, rel_path) for rel_path in tests]

        try:
            proc = subprocess.run(
                ["python3", "-m", "pytest", "-q", *test_paths],
                cwd=tmp,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired as e:
            return ExecutionResult(
                passed=False,
                returncode=-1,
                stdout=(e.stdout or ""),
                stderr=f"Execution timed out after {timeout}s",
            )

        return ExecutionResult(
            passed=proc.returncode == 0,
            returncode=proc.returncode,
            stdout=proc.stdout,
            stderr=proc.stderr,
        )
