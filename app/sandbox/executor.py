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


PIP_INSTALL_TIMEOUT = 180


@dataclass
class ExecutionResult:
    passed: bool
    returncode: int
    stdout: str
    stderr: str


def _requirement_names(path: str) -> set[str]:
    names = set()
    if not os.path.isfile(path):
        return names
    for line in open(path):
        line = line.split("#", 1)[0].strip()
        if not line or line.startswith("-"):
            continue
        # "pkg==1.2", "pkg>=1", "pkg[extra]", bare "pkg"
        for sep in ("==", ">=", "<=", "~=", "!=", ">", "<", "["):
            if sep in line:
                line = line.split(sep, 1)[0]
        names.add(line.strip().lower().replace("_", "-"))
    return names


def _install_new_requirements(tmp: str, base_dir: str | None) -> None:
    """Best effort, never raises. Install only the packages Code Agent
    ADDED to requirements.txt (its version in `tmp` minus the repo's
    original in `base_dir`), not the repo's whole frozen env.

    Installing the full pinned requirements of a real repo (an embeddings
    / LangGraph app pulls torch-class weight) is slow, OOMs a 2-4 GiB
    container, and mostly duplicates what the pipeline image already has.
    The generated change only needs whatever new library it introduced
    (pypdf, ...). --no-deps so pip's resolver never fights the image's
    own pins.
    """
    tmp_req = os.path.join(tmp, "requirements.txt")
    if not os.path.isfile(tmp_req):
        return
    base_req = os.path.join(base_dir, "requirements.txt") if base_dir else None
    added = _requirement_names(tmp_req) - _requirement_names(base_req or "")
    if not added:
        return
    try:
        subprocess.run(
            ["python3", "-m", "pip", "install", "--quiet", "--no-input",
             "--no-deps", *sorted(added)],
            capture_output=True, text=True, timeout=PIP_INSTALL_TIMEOUT,
        )
    except (subprocess.SubprocessError, OSError):
        pass


def execute(
    files: dict[str, str],
    tests: dict[str, str],
    base_dir: str | None = None,
    timeout: int = 60,
) -> ExecutionResult:
    """Writes files and tests into a fresh temp dir (seeded from base_dir if
    given), installs any newly-added third-party requirements, and runs
    pytest against the test files there.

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

        _install_new_requirements(tmp, base_dir)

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
