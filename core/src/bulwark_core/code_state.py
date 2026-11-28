"""Capture the code a run came from: the commit and a patch of uncommitted changes.

This follows decision 0004. The patch is built with a temporary index so the real index is left
alone, and with `git diff-index`, a plumbing command that ignores the user's diff settings.
"""

import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path


class NotAGitCheckoutError(RuntimeError):
    """The folder is not a git checkout with at least one commit, so a run there cannot repeat."""


@dataclass(frozen=True)
class CodeState:
    """The commit of a checkout, and a binary patch of every change since it.

    An empty `diff` means the working tree matched the commit.
    """

    commit: str
    diff: bytes


def _git(args: list[str], cwd: Path, env: dict[str, str] | None = None) -> bytes:
    git = shutil.which("git")
    if git is None:
        raise NotAGitCheckoutError("git is not installed or not on PATH")
    done = subprocess.run(  # noqa: S603
        [git, *args], cwd=cwd, env=env, capture_output=True, check=False
    )
    if done.returncode != 0:
        detail = done.stderr.decode("utf-8", errors="replace").strip()
        raise NotAGitCheckoutError(f"git {args[0]} failed in {cwd}: {detail}")
    return done.stdout


def capture_code_state(folder: Path) -> CodeState:
    """Return the commit and the uncommitted-changes patch of the checkout holding `folder`."""
    if not folder.is_dir():
        raise NotAGitCheckoutError(f"{folder} is not a folder")
    top = Path(_git(["rev-parse", "--show-toplevel"], folder).decode("utf-8").strip())
    commit = _git(["rev-parse", "HEAD"], top).decode("utf-8").strip()
    with tempfile.TemporaryDirectory() as scratch:
        env = dict(os.environ, GIT_INDEX_FILE=str(Path(scratch) / "index"))
        _git(["read-tree", "HEAD"], top, env)
        _git(["add", "-A"], top, env)
        diff = _git(["diff-index", "--cached", "--binary", "-p", "HEAD"], top, env)
    return CodeState(commit=commit, diff=diff)
