"""Fail a pull request that touches a gate path unless its body has the two gate-path lines.

GATE_PATHS, GATE_NAMES, GATE_PATTERNS and SETTINGS below say what counts as a gate path. Any link
counts too, whatever its name.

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
from typing import Any

# The gate paths under "Who merges a pull request" in AGENTS.md. Keep that list the same as this
# one. Gitleaks skips the findings .gitleaksignore lists, integration_needed.py can skip the
# integration tests, check_junit.py can turn the integration job green, and a change to this script
# changes what the others need. Every path here and below is in lower case, and the script compares
# in lower case, because Windows opens Conftest.py when pytest asks for conftest.py.
GATE_PATHS = (
    ".github",
    ".pre-commit-config.yaml",
    ".gitleaks.toml",
    ".gitleaksignore",
    "scripts/check_junit.py",
    "scripts/integration_needed.py",
    "scripts/path_guard.py",
)

# Settings files that count in every folder, because a tool may look in the folder it starts in or
# beside each file it checks. They can change what a check looks at, or which tools it uses.
GATE_NAMES = (
    "conftest.py",
    "pytest.toml",
    ".pytest.toml",
    "pytest.ini",
    ".pytest.ini",
    "tox.ini",
    "setup.cfg",
    # It can make the file a tool reads differ from the text git stores, which this script reads.
    ".gitattributes",
    # ruff skips the files these two name.
    ".gitignore",
    ".ignore",
    "ruff.toml",
    ".ruff.toml",
    "mypy.ini",
    ".mypy.ini",
    "uv.toml",
    # uv takes a path to a Python program in these two, not only a version.
    ".python-version",
    ".python-versions",
    ".tool-versions",
    # pytest skips a folder that holds this file or conda-meta/history, which is below.
    "pyvenv.cfg",
)

# Kinds of path. Each is under a word that AGENTS.md uses for it.
GATE_PATTERNS = {
    # Scripts that a check runs. Their own tests are ordinary tests.
    "scripts/": r"scripts/(?!tests/|test_[^/]*\.py$).*",
    # Python looks in these folders for every module, so a new one here can stand in for another.
    # Each holds one package: bulwark_core, and bulwark_<game> for the pack in games/<game>/.
    "src/": r"core/src/(?!bulwark_core/).*"
    r"|games/(?P<game>[^/]+)/adapter/src/(?!bulwark_(?P=game)/).*",
    # mypy looks here before it looks in the standard library.
    ".py": r"[^/]*\.py|(?!(core|games|scripts|docs)/)[^/]+/.*\.py",
    # Python runs these when it starts.
    "sitecustomize": r"(.*/)?sitecustomize(\.[^/]*)?(/.*)?",
    "usercustomize": r"(.*/)?usercustomize(\.[^/]*)?(/.*)?",
    ".pth": r".*\.pth",
    # Code that a diff does not show.
    ".pyc": r".*\.pyc",
    ".pyd": r".*\.pyd",
    ".so": r".*\.so",
    ".dll": r".*\.dll",
    ".exe": r".*\.exe",
    ".jar": r".*\.jar",
    # mypy reads this file and not the .py file beside it.
    ".pyi": r".*\.pyi",
    # Python takes these for an installed package, which can name a pytest plugin.
    ".dist-info": r"(.*/)?[^/]*\.dist-info(/.*)?",
    ".egg-info": r"(.*/)?[^/]*\.egg-info(/.*)?",
    # Environments and caches that a check would use again.
    ".venv": r"(.*/)?\.venv(-[^/]*)?(/.*)?",
    "conda-meta/history": r"(.*/)?conda-meta/history",
    ".mutation/": r"(.*/)?\.mutation(/.*)?",
    "__pycache__/": r"(.*/)?__pycache__(/.*)?",
    ".mypy_cache/": r"(.*/)?\.mypy_cache(/.*)?",
    ".ruff_cache/": r"(.*/)?\.ruff_cache(/.*)?",
    # mise picks the tools, and can set environment variables for them. rtx is its old name.
    "mise.toml": r"(.*/)?\.?(mise(rc)?|rtx)[./](.*\.)?(toml|lock)",
    # A short name that Windows makes for a longer one, such as GITHUB~1 for .github.
    "~1": r"(.*/)?[^/]*~[0-9][^/]*(/.*)?",
}
GATE_PATTERN = re.compile("|".join(GATE_PATTERNS.values()), re.DOTALL)

# The most bytes this script reads of a file, and of one line in it. The TOML parser can take
# minutes on a long line.
PROJECT_LIMITS = (64_000,) * 2  # All of it can be one line.
LOCK_LIMITS = (1_000_000, 2_000)
# A package pinned to one version, such as uv_build==0.13.14. The `^` keeps a link out.
PINNED = re.compile(r"^([\w.-]+)==[\w.]+")
# A file on PyPI's own host. The group is its name.
PYPI_FILE = re.compile(
    r"https://files\.pythonhosted\.org/packages/[0-9a-f]{2}/[0-9a-f]{2}/[0-9a-f]{60}/"
    r"([A-Za-z0-9_.!+-]+)"
)
SHA256 = re.compile(r"sha256:[0-9a-f]{64}")
# Other spellings of the words in a version, as Python's version rules read them.
VERSION_WORDS = {"alpha": "a", "beta": "b", "c": "rc", "pre": "rc", "preview": "rc"}
VERSION_WORDS |= {"rev": "post", "r": "post"}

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


def changed_paths(head: str) -> dict[str, bool]:
    """Every path that merging the pull request would add, change or delete on the base branch.

    The value is True when the path is a link or a submodule, before or after. A rename counts as a
    deletion and an addition, so moving a file out of a gate path shows. The list comes from git,
    not from GitHub's API, so it has no page limit.
    """
    parents = git("rev-list", "--parents", "--max-count=1", "HEAD").decode().split()[1:]
    if len(parents) != 2 or parents[1] != head:
        raise GuardError("HEAD is not the merge of this pull request's last commit into its base")
    # Without --ignore-submodules=none, a .gitmodules file in the pull request can hide a change.
    options = ["-r", "-z", "--raw", "--no-renames", "--ignore-submodules=none"]
    # Each field ends with a zero byte, so the last piece is empty.
    fields = git("diff-tree", *options, parents[0], "HEAD").split(b"\0")[:-1]
    # Each change is two fields: `:<old mode> <new mode> <old id> <new id> <letter>`, then the path.
    # A file's mode starts with 100, and 000000 means there is none.
    return {
        path.decode("utf-8", "surrogateescape"): any(
            not mode.startswith((b"100", b"000000")) for mode in entry[1:].split()[:2]
        )
        for entry, path in zip(fields[::2], fields[1::2], strict=True)
    }


def file_name(path: str) -> str:
    return posixpath.basename(path).casefold()


def is_gate_path(path: str) -> bool:
    if file_name(path) in GATE_NAMES:
        return True
    path = path.casefold()
    if GATE_PATTERN.fullmatch(path):
        return True
    return any(path == gate or path.startswith(f"{gate}/") for gate in GATE_PATHS)


def read_toml(text: bytes, most: int, most_in_a_line: int) -> dict[str, Any]:
    if len(text) > most or any(len(line) > most_in_a_line for line in text.split(b"\n")):
        raise ValueError
    return tomllib.loads(text.decode())


def drop(table: dict[str, Any], *keys: str) -> None:
    for key in table.keys() & set(keys):
        del table[key]


def project_settings(data: dict[str, Any]) -> list[str]:
    """Everything in a pyproject.toml file but its version, its description and its dependencies.

    A package that a dependency brings in is in uv.lock. The packages that build the project are
    not, so those stay. An exact version is cut to `==`, so losing it still shows.
    """
    if "pytest11" in repr(data):
        raise ValueError  # The name that makes pytest load a plugin from an installed package.
    drop(data, "dependency-groups")
    project = data.get("project", {})
    drop(project, "version", "description", "dependencies", "optional-dependencies")
    build = data.get("build-system", {})
    if "requires" in build:
        build["requires"] = [PINNED.sub(r"\1==", name) for name in build["requires"]]
    # As text, because Python reads 1 and True as equal.
    return [repr(data)]


def same_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def same_version(version: str) -> list[int | str]:
    """The numbers, words and marks in a version, so that 1.0rc1 and 1.0.RC01 give the same."""
    parts = re.findall(r"[0-9]+|[a-z]+|[!+]", version.lower())
    return [int(part) if part.isdigit() else VERSION_WORDS.get(part, part) for part in parts]


def is_own_file(package: dict[str, Any], url: str, *, wheel: bool) -> bool:
    """If `url` is a file that PyPI holds for this package and version."""
    match = PYPI_FILE.fullmatch(url.replace("%21", "!").replace("%2B", "+"))
    if not match:
        return False
    file = match[1]
    if wheel:
        # <name>-<version>-<build, often left out>-<python>-<abi>-<platform>.whl
        parts = file.split("-")
        if not file.endswith(".whl") or len(parts) not in (5, 6):
            return False
        name, version = parts[:2]
    else:
        # <name>-<version>.tar.gz, where an old name can hold a dash.
        stem = re.sub(r"\.(tar\.gz|zip)$", "", file)
        name, dash, version = stem.rpartition("-")
        if stem == file or not dash:
            return False
    # Each on its own, because `a_1-1.0` and `a-1_1.0` would read the same as one text.
    return same_name(name) == same_name(package["name"]) and same_version(version) == same_version(
        package["version"]
    )


def lock_sources(data: dict[str, Any]) -> list[str]:
    """Each package in a uv.lock file with its source, and each file whose hash is not SHA-256 or
    that is not that package's own file on PyPI. A file with no hash is a KeyError.
    """
    found = []
    for package in data.get("package", []):
        found.append(f"{package['name']} {package['source']!r}")
        files = [(file, True) for file in package.get("wheels", [])]
        if "sdist" in package:
            files.append((package["sdist"], False))
        found += [
            repr(file)
            for file, wheel in files
            if not SHA256.fullmatch(file["hash"])
            or not is_own_file(package, file["url"], wheel=wheel)
        ]
    return found


# Files that count only when what this returns for them changes.
SETTINGS = {
    "pyproject.toml": (project_settings, PROJECT_LIMITS),
    "uv.lock": (lock_sources, LOCK_LIMITS),
}


def listed(commit: str, path: str) -> list[bytes]:
    """`<mode> <type> <id> <path>`, or nothing when the commit has no such file."""
    # Without --literal-pathspecs, git reads a path that starts with a colon as a pattern.
    return git("--literal-pathspecs", "ls-tree", commit, "--", path).split()


def settings(entry: list[bytes], path: str) -> list[str]:
    read, limits = SETTINGS[file_name(path)]
    text = git("cat-file", "blob", entry[2].decode()) if entry else b""
    return read(read_toml(text, *limits))


def changes_settings(path: str) -> bool:
    if file_name(path) not in SETTINGS:
        return False
    before, after = listed("HEAD^1", path), listed("HEAD", path)
    if not before and not after:
        return True  # A changed file is in one of the two, so git misread this name.
    try:
        return settings(before, path) != settings(after, path)
    except (ValueError, TypeError, AttributeError, KeyError, RecursionError):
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
        gates = [
            path
            for path, is_link in changed.items()
            if is_link or is_gate_path(path) or changes_settings(path)
        ]
    except KeyError as error:
        print(f"path guard: the environment variable {error} is not set")
        return 1
    except (GuardError, OSError, ValueError, subprocess.CalledProcessError) as error:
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
