"""The cloned target repo: git operations and the file tools agents use.

Every path an agent passes is resolved and checked to stay inside the
clone. Writes to .git and .github are refused: issue text is untrusted and
could try to plant a hook or a CI workflow.
"""

import os
import subprocess

MAX_LISTED = 500
MAX_MATCHES = 100
MAX_READ_LINES = 400


def git(args: list[str], cwd: str | None = None, check: bool = True) -> str:
    proc = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
    if check and proc.returncode != 0:
        # Never echo args that may carry a token.
        safe = " ".join("<url>" if a.startswith("https://") else a for a in args)
        detail = (proc.stderr or proc.stdout).strip()
        raise RuntimeError(f"git {safe} failed ({proc.returncode}): {detail}")
    return proc.stdout


def auth_url(repo_full_name: str, token: str) -> str:
    return f"https://x-access-token:{token}@github.com/{repo_full_name}.git"


def clone(repo_full_name: str, dest: str, token: str) -> None:
    """Clones the default branch, then removes the token from .git/config."""
    git(["clone", "--depth", "1", auth_url(repo_full_name, token), dest])
    git(["remote", "set-url", "origin", f"https://github.com/{repo_full_name}.git"], cwd=dest)


def changed_files(root: str) -> list[str]:
    git(["add", "-A"], cwd=root)
    return git(["diff", "--cached", "--name-only"], cwd=root).split()


def tree_id(root: str) -> str:
    """Identifies the exact working tree content, ignoring git ignored files."""
    git(["add", "-A"], cwd=root)
    return git(["write-tree"], cwd=root).strip()


def diff(root: str) -> str:
    git(["add", "-A"], cwd=root)
    return git(["diff", "--cached"], cwd=root)


def restore(root: str, paths: set[str]) -> list[str]:
    """Undoes changes to those of `paths` that were changed."""
    touched = sorted(paths.intersection(changed_files(root)))
    if touched:
        git(["checkout", "HEAD", "--", *touched], cwd=root)
    return touched


def resolve(root: str, path: str, writing: bool = False) -> str:
    root = os.path.realpath(root)
    full = os.path.realpath(os.path.join(root, path))
    if full != root and not full.startswith(root + os.sep):
        raise ValueError(f"{path} is outside the repository")
    top = os.path.relpath(full, root).split(os.sep)[0].lower()
    if top == ".git" or (writing and top == ".github"):
        raise ValueError(f"{path} is protected")
    return full


def file_tools(root: str) -> list:
    """Read-only and write tools bound to one clone. ADK builds each tool's
    schema from the signature and docstring."""

    def list_files() -> dict:
        """List the files in the repository."""
        names = git(["ls-files", "-co", "--exclude-standard"], cwd=root).splitlines()
        return {"files": names[:MAX_LISTED], "truncated": len(names) > MAX_LISTED}

    def search(pattern: str) -> dict:
        """Search file contents with an extended regular expression.

        Args:
            pattern: the regular expression to search for.
        """
        out = git(["grep", "-nI", "--untracked", "-E", "-e", pattern], cwd=root, check=False)
        lines = [line[:300] for line in out.splitlines()]
        return {"matches": lines[:MAX_MATCHES], "truncated": len(lines) > MAX_MATCHES}

    def read_file(path: str, start_line: int = 1) -> dict:
        """Read a file from the repository, up to 400 lines per call.

        Args:
            path: path relative to the repository root.
            start_line: first line to return, counted from 1.
        """
        try:
            with open(resolve(root, path), errors="replace") as f:
                lines = f.readlines()
        except (OSError, ValueError) as e:
            return {"error": str(e)}
        start = max(start_line, 1) - 1
        return {
            "content": "".join(lines[start:start + MAX_READ_LINES]),
            "total_lines": len(lines),
        }

    def write_file(path: str, content: str) -> dict:
        """Create a file, or replace its whole content.

        Args:
            path: path relative to the repository root.
            content: the complete new content.
        """
        try:
            full = resolve(root, path, writing=True)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w") as f:
                f.write(content)
        except (OSError, ValueError) as e:
            return {"error": str(e)}
        return {"written": path}

    def edit_file(path: str, old_text: str, new_text: str) -> dict:
        """Replace one exact, unique piece of text in a file.

        Args:
            path: path relative to the repository root.
            old_text: text that occurs exactly once in the file.
            new_text: its replacement.
        """
        try:
            full = resolve(root, path, writing=True)
            with open(full) as f:
                content = f.read()
            count = content.count(old_text)
            if count != 1:
                return {"error": f"old_text occurs {count} times, it must occur exactly once"}
            with open(full, "w") as f:
                f.write(content.replace(old_text, new_text))
        except (OSError, ValueError) as e:
            return {"error": str(e)}
        return {"edited": path}

    return [list_files, search, read_file, write_file, edit_file]
