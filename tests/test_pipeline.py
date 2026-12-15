"""Offline tests: the models are faked, git and the sandbox are real.
The first run needs network access to build the sandbox virtualenv."""

import asyncio
import json

import pytest

from app import logs
from app.pipeline import orchestrator
from app.sandbox.executor import ExecutionResult, execute
from app.tools import workspace


def make_repo(path, files):
    path.mkdir(exist_ok=True)
    for name, content in files.items():
        (path / name).write_text(content)
    workspace.git(["init", "-q"], cwd=str(path))
    workspace.git(["add", "-A"], cwd=str(path))
    workspace.git(["-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "init"],
                  cwd=str(path))


def result(code, *failures):
    return ExecutionResult(code, "output", frozenset(failures))


@pytest.mark.parametrize("path", ["../x", "/etc/passwd", ".git/config", "link/x"])
def test_paths_cannot_escape(tmp_path, path):
    (tmp_path / "repo").mkdir()
    (tmp_path / "repo" / "link").symlink_to(tmp_path)
    with pytest.raises(ValueError):
        workspace.resolve(str(tmp_path / "repo"), path)


def test_workflows_cannot_be_written(tmp_path):
    with pytest.raises(ValueError):
        workspace.resolve(str(tmp_path), ".github/workflows/x.yml", writing=True)


def test_verification_rules():
    changed = ["a.py", "test_a.py"]
    find = orchestrator.find_problem
    assert find(result(0), result(0), changed) is None
    assert find(result(1, "t::old"), result(1, "t::old"), changed) is None
    assert "t::new" in find(result(1, "t::old"), result(1, "t::old", "t::new"), changed)
    assert find(result(1, "test_old.py"), result(1, "test_old.py::t"), changed) is None
    assert "test_a.py" in find(result(1, "test_a.py"), result(1, "test_a.py"), changed)
    assert find(result(0), result(0), ["a.py"])
    assert find(result(0), result(0), [])


def test_restore_undoes_only_listed_files(tmp_path):
    make_repo(tmp_path / "repo", {"test_old.py": "old", "a.py": "old"})
    for name in ("test_old.py", "a.py"):
        (tmp_path / "repo" / name).write_text("new")
    assert workspace.restore(str(tmp_path / "repo"), {"test_old.py"}) == ["test_old.py"]
    assert workspace.changed_files(str(tmp_path / "repo")) == ["a.py"]


def test_unchanged_tree_is_not_tested_twice(tmp_path, monkeypatch):
    from app.sandbox import executor
    make_repo(tmp_path / "repo", {"a.py": "x"})
    calls = []
    monkeypatch.setattr(executor, "execute", lambda d, ignore=(): calls.append(1) or result(0))
    runner = executor.Runner(str(tmp_path / "repo"))
    runner.run(); runner.run()
    assert (runner.runs, runner.hits) == (1, 1)
    (tmp_path / "repo" / "a.py").write_text("y")
    runner.run()
    runner.run(ignore={"t.py"})
    assert (runner.runs, runner.hits) == (3, 1)


def test_run_log_file_has_debug_console_does_not(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(logs, "LOG_DIR", str(tmp_path))
    logger = logs.run_logger("local-abcd1234")
    logger.info("stage line")
    logger.debug("detail line")
    logs.close(logger)
    text = (tmp_path / "local-abcd1234.log").read_text()
    assert "stage line" in text and "detail line" in text and "[pipeline abcd1234]" in text
    out = capsys.readouterr().out
    assert "stage line" in out and "detail line" not in out


def test_removals_are_rejected():
    def diff(path, *lines):
        return "\n".join([f"diff --git a/{path} b/{path}", *lines])

    find = orchestrator.find_removals
    assert find(diff("requirements.txt", "-python-dateutil==2.9", "+python-multipart"))
    assert not find(diff("requirements.txt", "-numpy==1.0", "+numpy==2.0"))
    assert find(diff("tests/test_a.py", '-    assert "x" in y', '+    assert "z" in y'))
    assert not find(diff("tests/test_a.py", "-    assert a", "+        assert a"))
    assert not find(diff("main.py", "-    assert a"))


def test_sandbox_hides_secrets_and_git(tmp_path, monkeypatch):
    monkeypatch.setenv("GOOGLE_API_KEY", "secret")
    make_repo(tmp_path / "repo", {"test_env.py": (
        "import os\n"
        "def test_clean():\n"
        "    assert 'GOOGLE_API_KEY' not in os.environ\n"
        "    assert not os.path.exists('.git')\n"
    )})
    run = execute(str(tmp_path / "repo"))
    assert run.passed, run.output


def test_broken_file_does_not_hide_other_tests(tmp_path):
    make_repo(tmp_path / "repo", {
        "test_broken.py": "import nope\n",
        "test_ok.py": "def test_ok():\n    assert False\n",
    })
    run = execute(str(tmp_path / "repo"))
    assert run.failures == {"test_broken.py", "test_ok.py::test_ok"}, run.output


def fake_models(repo_holder, verdicts, no_change=False):
    """Stands in for Conversation: the coder writes a change, the reviewer
    returns the next verdict."""

    class Fake:
        def __init__(self, agent, max_llm_calls=10, log=None):
            self.name = agent.name
            self.tokens = [0, 0]

        async def send(self, message):
            if self.name == "coder" and no_change:
                return "NO_CHANGE: already there"
            if self.name == "coder":
                (repo_holder["dir"] / "calc.py").write_text("def double(x):\n    return x * 2\n")
                (repo_holder["dir"] / "test_calc.py").write_text(
                    "from calc import double\ndef test_double():\n    assert double(2) == 4\n")
                return "added double"
            if self.name == "reviewer":
                return json.dumps({"verdict": verdicts.pop(0), "feedback": "try again"})
            return "description"

    return Fake


@pytest.mark.parametrize("verdicts, status", [
    ([], "no_change"),
    (["REQUEST_CHANGES", "APPROVE"], "dry_run"),
    (["REQUEST_CHANGES"] * 3, "failed_review"),
])
def test_pipeline_review_loop(tmp_path, monkeypatch, verdicts, status):
    holder = {}

    def fake_clone(name, dest, token):
        from pathlib import Path
        holder["dir"] = Path(dest)
        make_repo(holder["dir"], {"calc.py": ""})

    from app.pipeline.run_store import LocalJSONRunStore
    monkeypatch.setattr(logs, "LOG_DIR", str(tmp_path / "logs"))
    store = LocalJSONRunStore(str(tmp_path / "runs"))
    monkeypatch.setattr(orchestrator, "get_run_store", lambda: store)
    monkeypatch.setattr(orchestrator, "github_token", lambda: "t")
    monkeypatch.setattr(orchestrator.workspace, "clone", fake_clone)
    monkeypatch.setattr(orchestrator, "Conversation", fake_models(holder, verdicts, status == "no_change"))
    monkeypatch.setattr(orchestrator, "publish", lambda *a: pytest.fail("dry run pushed"))
    for name in ("build_coder", "build_reviewer", "build_writer"):
        agent = type("A", (), {"name": name.removeprefix("build_")})()
        monkeypatch.setattr(orchestrator, name, lambda *a, agent=agent: agent)

    issue = {"repo_full_name": "o/r", "issue_number": 1, "issue_title": "t", "issue_body": "b"}
    run = asyncio.run(orchestrator.run_pipeline("local-test", issue, dry_run=True))
    assert run["status"] == status
