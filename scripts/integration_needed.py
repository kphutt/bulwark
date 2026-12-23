"""Decide whether a pull request needs the integration tests, for the integration workflow.

    python scripts/integration_needed.py

Run it from the root of the checkout. The workflow runs the base branch's copy of this file. It
prints `needed=false` when every changed file is a doc, and `needed=true` otherwise. The workflow
appends that line to its step output.

GitHub checks out a pull request as a merge commit whose first parent is the base branch, so the
changed files are the ones that differ between that parent and HEAD. Anything this script cannot
read, or does not know, means the tests run: no merge commit, a failed or empty diff, a rename, a
link, or a file outside the list below.
"""

from __future__ import annotations

import re
import subprocess
import sys

# The docs: these files, and every .md file under docs/. No integration test depends on what they
# say. test_recorded_run_integration.py reads every file of the checkout and compares it with a
# fresh clone, but only for a match, so a doc's text does not matter to it. Do not add a file that
# a test reads for its content, such as games/mindustry/README.md, which test_maps.py reads. The
# backlog check reads the bulwark-*.md files, but in the verify workflow.
ROOT_DOCS = {
    "AGENTS.md",
    "CLAUDE.md",
    "README.md",
    "ROADMAP.md",
    "SECURITY.md",
    "bulwark-archive.md",
    "bulwark-backlog.md",
    "bulwark-notes.md",
}

# One `git diff --raw` entry for a plain file that was added, edited or deleted. A rename, a mode
# change, a symbolic link and a submodule do not match.
PLAIN_CHANGE = re.compile(
    r":(?:000000 100644 \w+ \w+ A|100644 100644 \w+ \w+ M|100644 000000 \w+ \w+ D)"
)


def git(*args: str) -> str | None:
    """Return what git prints, or None when it fails."""
    done = subprocess.run(["git", *args], capture_output=True, check=False)  # noqa: S603, S607
    return done.stdout.decode("utf-8", errors="replace") if done.returncode == 0 else None


def is_doc(path: str) -> bool:
    return path in ROOT_DOCS or (path.startswith("docs/") and path.endswith(".md"))


def only_docs(diff: str) -> bool:
    """Say whether `git diff --raw -z` output holds at least one change, and only docs.

    Each entry is its details, a NUL, the path, and a NUL, so any character in a path is safe.
    """
    *fields, rest = diff.split("\0")
    if rest or not fields or len(fields) % 2:
        return False
    return all(
        PLAIN_CHANGE.fullmatch(details) is not None and is_doc(path)
        for details, path in zip(fields[::2], fields[1::2], strict=True)
    )


def needed() -> bool:
    # With no second parent, HEAD is not GitHub's merge commit, and HEAD^1 is not the base.
    if git("rev-parse", "--verify", "--quiet", "HEAD^2") is None:
        return True
    # A committed .gitmodules can hide a submodule change from git diff, so ask for all of them.
    options = ("--raw", "-z", "--find-renames", "--ignore-submodules=none")
    diff = git("diff", *options, "HEAD^1", "HEAD")
    return diff is None or not only_docs(diff)


if __name__ == "__main__":
    # No file name is printed, because the runner reads commands from a step's output.
    sys.stdout.write(f"needed={'true' if needed() else 'false'}\n")
