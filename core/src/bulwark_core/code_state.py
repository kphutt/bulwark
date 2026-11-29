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


class DirtySubmoduleError(RuntimeError):
    """A submodule has changes the patch cannot hold, so the record could not repeat the run."""


class NestedRepositoryError(RuntimeError):
    """A git repository sits in the tree but is not a submodule, so its edits would be lost."""


@dataclass(frozen=True)
class CodeState:
    """The commit of a checkout, and a binary patch of every change since it.

    An empty `diff` means the working tree matched the commit.
    """

    commit: str
    diff: bytes


# Variables that decide which repository, index, object store or config file git reads. Git sets
# some of them for a hook (`GIT_INDEX_FILE` and `GIT_PREFIX` on `git commit -a`) and a caller may
# set any of them. This is the list `git rev-parse --local-env-vars` prints (git-rev-parse(1)),
# minus `GIT_CONFIG_PARAMETERS` and `GIT_CONFIG_COUNT`. Git's own submodule code clears the same
# list, and keeps those two too. They carry config the caller set on purpose, `-c name=value` or
# `GIT_CONFIG_COUNT` pairs. Git reads `safe.directory` only from system, global or command-line
# config, so for one run these are the only way to set it, and clearing them could make a
# checkout fail with "dubious ownership". Each entry is documented in git(1), "Git
# Repository": `GIT_DIR`, `GIT_COMMON_DIR`, `GIT_WORK_TREE`, `GIT_INDEX_FILE`,
# `GIT_OBJECT_DIRECTORY`, `GIT_ALTERNATE_OBJECT_DIRECTORIES`, `GIT_PREFIX`, `GIT_SHALLOW_FILE`,
# `GIT_GRAFT_FILE`, `GIT_NO_REPLACE_OBJECTS`, `GIT_REPLACE_REF_BASE` and
# `GIT_IMPLICIT_WORK_TREE`. `GIT_CONFIG` is in git-config(1), "Environment". `GIT_DIFF_OPTS` is not
# on that list. It is added because it changes the patch text (git(1), "Git Diffs").
_CLEARED_GIT_VARIABLES = frozenset(
    {
        "GIT_ALTERNATE_OBJECT_DIRECTORIES",
        "GIT_CONFIG",
        "GIT_OBJECT_DIRECTORY",
        "GIT_DIR",
        "GIT_WORK_TREE",
        "GIT_IMPLICIT_WORK_TREE",
        "GIT_GRAFT_FILE",
        "GIT_INDEX_FILE",
        "GIT_NO_REPLACE_OBJECTS",
        "GIT_REPLACE_REF_BASE",
        "GIT_PREFIX",
        "GIT_SHALLOW_FILE",
        "GIT_COMMON_DIR",
        "GIT_DIFF_OPTS",
    }
)


def _git_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    """Return the environment for a git call: the caller's own, minus what picks the repository.

    The capture finds the repository from the folder it is given, never from a variable the
    caller happens to export. Without this, a run started from a git hook reads the hook's index
    and records the wrong tree.
    """
    env = {key: value for key, value in os.environ.items() if key not in _CLEARED_GIT_VARIABLES}
    env.update(extra or {})
    return env


def _git(args: list[str], cwd: Path, env: dict[str, str] | None = None) -> bytes:
    git = shutil.which("git")
    if git is None:
        raise NotAGitCheckoutError("git is not installed or not on PATH")
    done = subprocess.run(  # noqa: S603
        [git, *args], cwd=cwd, env=_git_env(env), capture_output=True, check=False
    )
    if done.returncode != 0:
        detail = done.stderr.decode("utf-8", errors="replace").strip()
        raise NotAGitCheckoutError(f"git {args[0]} failed in {cwd}: {detail}")
    return done.stdout


def _decode_path(raw: bytes) -> str:
    """Decode one path as the file system does, or show its stray bytes as escapes."""
    try:
        return os.fsdecode(raw)
    except UnicodeDecodeError:
        return raw.decode("utf-8", errors="backslashreplace")


def _scan_status(out: bytes, top: Path) -> tuple[list[str], list[str]]:
    """Read `git status --porcelain=v2 -z` output and return (dirty submodules, nested repos).

    Git writes paths as raw bytes, so the output stays bytes and each path is decoded alone, with
    the file system's own rules. A name that is not UTF-8 is then kept, not a crash. A rename
    entry (`2 `) is followed by its original path as a field of its own, which is skipped. An
    untracked folder that holds a `.git` is a git repository that is not a registered submodule.
    """
    dirty: list[str] = []
    nested: list[str] = []
    entries = iter(out.split(b"\0"))
    for entry in entries:
        if entry[:2] in (b"1 ", b"2 "):
            parts = entry.split(b" ", 8 if entry[:1] == b"1" else 9)
            flags = parts[2]  # "N..." for a plain file, "S<c><m><u>" for a submodule
            if flags.startswith(b"S") and flags[2:] != b"..":
                dirty.append(_decode_path(parts[-1]))
            if entry[:1] == b"2":
                next(entries, None)  # the original path of a rename, not an entry of its own
        elif entry[:2] == b"? ":
            name = _decode_path(entry[2:])
            # Git marks an untracked folder with a trailing slash. A symlink has none, and `git
            # add -A` stores it as a link, so a link to a repository outside the tree loses nothing.
            if name.endswith("/") and (top / name / ".git").exists():
                nested.append(name.rstrip("/"))
    return dirty, nested


def capture_code_state(folder: Path) -> CodeState:
    """Return the commit and the uncommitted-changes patch of the checkout holding `folder`."""
    if not folder.is_dir():
        raise NotAGitCheckoutError(f"{folder} is not a folder")
    top = Path(_git(["rev-parse", "--show-toplevel"], folder).decode("utf-8").strip())
    commit = _git(["rev-parse", "HEAD"], top).decode("utf-8").strip()
    status = _git(
        ["status", "--porcelain=v2", "-z", "--ignore-submodules=none", "--untracked-files=all"],
        top,
    )
    dirty, nested = _scan_status(status, top)
    if dirty:
        raise DirtySubmoduleError(
            f"submodule {', '.join(dirty)} has uncommitted changes or untracked files that "
            "code.diff cannot hold. Commit or clean them, then start the run again."
        )
    if nested:
        raise NestedRepositoryError(
            f"{', '.join(nested)} is a git repository inside the tree that is not a registered "
            "submodule, so code.diff would hold only its commit and lose its edits. Register "
            "it as a submodule, move it out of the tree, or ignore it, then start the run again."
        )
    with tempfile.TemporaryDirectory() as scratch:
        env = {"GIT_INDEX_FILE": str(Path(scratch) / "index")}
        _git(["read-tree", "HEAD"], top, env)
        _git(["add", "-A"], top, env)
        diff = _git(["diff-index", "--cached", "--binary", "-p", "HEAD"], top, env)
    return CodeState(commit=commit, diff=diff)
