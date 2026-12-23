"""Fail a pull request that touches a gate path unless its body has the two gate-path lines.

.github/workflows/path-guard.yml runs this in a checkout of the pull request's merge commit, whose
first parent is the base branch. It reads two environment variables: PR_BODY, the pull request's
body, and PR_HEAD_SHA, the commit the check reports on. The two lines are:

    Security review: https://github.com/...

    Gate paths: neutral. What changes, in a few words.

The word after `Gate paths:` is strengthens, neutral or weakens. Each line starts at the left edge,
has a blank line above it unless it is the first line of the body, and appears once. Both sit above
any HTML tag, HTML comment or code fence in the body. Those, and a link that starts on the line
above, can hide a line from a person who reads the page.

It exits 0 when no gate path changed or both lines are there, and 1 otherwise, which includes
anything it cannot read. It does not judge the review or the word chosen. Whoever merges does.
"""

from __future__ import annotations

import os
import posixpath
import re
import subprocess
import sys
import tomllib

# The gate paths under "Who merges a pull request" in AGENTS.md. Keep that list the same as this
# one. Gitleaks skips the findings .gitleaksignore lists, integration_needed.py can skip the
# integration tests, check_junit.py can turn the integration job green, and a change to this script
# changes what the others need.
GATE_PATHS = (
    ".github",
    ".pre-commit-config.yaml",
    ".gitleaks.toml",
    ".gitleaksignore",
    "scripts/check_junit.py",
    "scripts/integration_needed.py",
    "scripts/path_guard.py",
)

# Files that can change which tests pytest runs, or what it reports. Each counts in every folder,
# because the folder pytest starts its search in depends on the command. pyproject.toml counts too,
# but only when its pytest settings or its pytest plugins change. .gitattributes is here because it
# can make the file that pytest reads differ from the text git stores, which this script reads.
GATE_NAMES = (
    "conftest.py",
    "pytest.toml",
    ".pytest.toml",
    "pytest.ini",
    ".pytest.ini",
    "tox.ini",
    "setup.cfg",
    ".gitattributes",
)

REVIEW = "Security review: "
VERDICT = "Gate paths: "
# The link needs a host and a path, so `https://...` does not pass.
REVIEW_LINE = re.compile(REVIEW + r"https://[\w-]+(\.[\w-]+)+/\S.*")
# The word needs something after it: what changes.
VERDICT_LINE = re.compile(VERDICT + r"(?i:strengthens|neutral|weakens)\b\W+\w.*")
# An HTML tag or comment, or a code fence.
CAN_HIDE = re.compile(r"<[A-Za-z/!?]|```|~~~")


class GuardError(Exception):
    """The pull request could not be read, so the check fails."""


def git(*args: str) -> bytes:
    command = ["git", *args]
    return subprocess.run(command, check=True, capture_output=True).stdout  # noqa: S603


def changed_paths(head: str) -> list[str]:
    """Every path that merging the pull request would add, change or delete on the base branch.

    A rename counts as a deletion and an addition, so moving a file out of a gate path shows. The
    list comes from git, not from GitHub's API, so it has no page limit.
    """
    parents = git("rev-list", "--parents", "--max-count=1", "HEAD").decode().split()[1:]
    if len(parents) != 2 or parents[1] != head:
        raise GuardError("HEAD is not the merge of this pull request's last commit into its base")
    # Without --ignore-submodules=none, a .gitmodules file in the pull request can hide a change.
    options = ["-r", "-z", "--name-only", "--no-renames", "--ignore-submodules=none"]
    names = git("diff-tree", *options, parents[0], "HEAD")
    return [name.decode("utf-8", "surrogateescape") for name in names.split(b"\0") if name]


def file_name(path: str) -> str:
    # In lower case, because Windows opens Conftest.py when pytest asks for conftest.py.
    return posixpath.basename(path).lower()


def is_gate_path(path: str) -> bool:
    if file_name(path) in GATE_NAMES:
        return True
    return any(path == gate or path.startswith(f"{gate}/") for gate in GATE_PATHS)


def pytest_settings(commit: str, path: str) -> tuple[object, object]:
    """The pytest settings and the pytest plugins in the pyproject.toml file at `path`.

    Each is None if the file has none. pytest loads the plugins of every installed package.
    """
    # The entry is `<mode> <type> <id> <path>`, or nothing when the commit has no such file. Without
    # --literal-pathspecs, git reads a path that starts with a colon as a pattern.
    entry = git("--literal-pathspecs", "ls-tree", commit, "--", path).split()
    if not entry:
        return None, None
    if not entry[0].startswith(b"100"):
        raise ValueError  # A link or a submodule.
    text = git("cat-file", "blob", entry[2].decode())
    if len(text) > 64_000:
        raise ValueError  # The parser can take minutes on a long line.
    data = tomllib.loads(text.decode())
    plugins = data.get("project", {}).get("entry-points", {}).get("pytest11")
    return data.get("tool", {}).get("pytest"), plugins


def changes_pytest_settings(path: str) -> bool:
    if file_name(path) != "pyproject.toml":
        return False
    try:
        return pytest_settings("HEAD^1", path) != pytest_settings("HEAD", path)
    except (ValueError, AttributeError, RecursionError):
        return True  # Not a file with settings this script can read, so it counts.


def marked_lines(body: str) -> list[tuple[str, bool]]:
    """Each line of `body` that starts like one of the two, and if a blank line is above it."""
    found: list[tuple[str, bool]] = []
    previous = ""
    # Only the line ends Markdown knows. str.splitlines() would also split on others.
    for line in body.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if CAN_HIDE.search(line):
            break
        if line.startswith((REVIEW, VERDICT)):
            found.append((line, not previous.strip(" \t")))
        previous = line
    return found


def problems(body: str) -> list[str]:
    """What is wrong with the two lines in `body`. Empty when both are right."""
    lines = marked_lines(body)
    wrong = []
    for prefix, pattern, want in (
        (REVIEW, REVIEW_LINE, "a link that starts with https://"),
        (VERDICT, VERDICT_LINE, "strengthens, neutral or weakens, then what changes"),
    ):
        matches = [match for match in lines if match[0].startswith(prefix)]
        if len(matches) != 1:
            wrong.append(f"needs one line that starts `{prefix}`, found {len(matches)}")
            continue
        line, blank_above = matches[0]
        # With no blank line above, a line can be part of a link's title or of a quote.
        if not blank_above:
            wrong.append(f"needs a blank line above `{prefix}`")
        elif not pattern.fullmatch(line):
            wrong.append(f"after `{prefix}` the line needs {want}")
    return wrong


def main() -> int:
    try:
        body = os.environ["PR_BODY"]
        changed = changed_paths(os.environ["PR_HEAD_SHA"])
        gates = [path for path in changed if is_gate_path(path) or changes_pytest_settings(path)]
    except KeyError as error:
        print(f"path guard: the environment variable {error} is not set")
        return 1
    except (GuardError, OSError, subprocess.CalledProcessError) as error:
        print(f"path guard: cannot list the changed files: {error}")
        return 1
    if not gates:
        print("path guard: no gate path changed")
        return 0
    print("path guard: this pull request changes gate paths:")
    for path in gates:
        # !a keeps a line break in a file name from starting a new line in the log. The runner can
        # take `##[` as the start of a command anywhere in a line.
        print(f"  {path!a}".replace("##[", "# #["))
    wrong = problems(body)
    if not wrong:
        print("path guard: the body has both lines")
        return 0
    print("path guard: the pull request body")
    for problem in wrong:
        print(f"  {problem}")
    print("Put a blank line above each line, and both above any HTML, HTML comment or code fence.")
    print("AGENTS.md, under Checks, shows both lines. Editing the body runs this check again.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
