"""Mutation testing for the changed Python source, through mutmut.

    python scripts/mutate.py                      # changes since origin/main
    python scripts/mutate.py --base main          # changes since another ref
    python scripts/mutate.py core/src/bulwark_core/scoring.py   # every function in these files

mutmut makes small changes, called mutants, to the source and runs the tests that reach each
changed line. A mutant the tests catch is killed. A mutant they miss survived: the tests do not
pin that line. This script runs mutmut on the source a change touched and exits non-zero when
any mutant is not killed.

The source is the `src/` folder of each workspace member, set in the `[tool.mutmut]` table every
member's pyproject must have, today `core/` and `games/mindustry/adapter/`, and the repo's own
tooling in `scripts/`, through the root pyproject's table. mutmut handles one source folder per
run, so the script runs it once per member, from that member's folder (the repo root for
`scripts/`), against that member's tests. A file in a `tests` folder is never mutated.

With a base ref, the script reads the diff from the merge base of that ref and HEAD, uncommitted
edits to tracked files included, and keeps each function that holds a changed line. mutmut
mutates functions and methods only, so a function is the finest scope it has. A changed line
outside every function is listed, and not mutated.

Each run starts from an empty copy folder (the member's `mutants_dir`), so no result is left
over from another branch.
mutmut runs the member's whole test suite once before it mutates anything, so even a small run
takes minutes. It is slow, so it is a command to run before opening a pull request, not a hook.

A change that only deletes lines counts as a change to the function the lines were deleted from.
A changed function that mutmut makes no mutant for, such as one with a decorator other than
staticmethod or classmethod, is listed by name and fails the run.

Exit codes: 0 when every mutant is killed; 1 when one survives or is not killed for any other
reason, a timeout included; 2 on a usage or setup error, a file outside the repo included; 3 when
no mutant is left alive but some changed source has none: a changed line outside every function
with no changed function beside it, or a changed function mutmut makes no mutant for.
"""

from __future__ import annotations

import argparse
import ast
import fnmatch
import io
import os
import re
import shutil
import subprocess
import sys
import tomllib
from collections import Counter
from pathlib import Path, PurePosixPath
from typing import Any

REPO = Path(__file__).resolve().parent.parent
# The statuses that count as caught. A "segfault" crashed the test process, so the tests noticed
# it. A "timeout" does not count: on a busy machine a mutant can pass its time limit while its
# process is still starting, before any test runs, so a timeout proves nothing by itself.
KILLED = {"killed", "segfault", "caught by type check"}
HUNK = re.compile(r"^@@ -\d+(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
# The lines git can print between a file's `diff --git` line and its first hunk.
HEADER = (
    "--- ",
    "index ",
    "old mode ",
    "new mode ",
    "deleted file mode ",
    "new file mode ",
    "similarity index ",
    "dissimilarity index ",
    "rename from ",
    "rename to ",
    "copy from ",
    "copy to ",
    "Binary files ",
)
RESULT = re.compile(r"^\s+(\S+): (.+)$")
# mutmut's name for a method joins the class and the method with this character.
SEPARATOR = "ǁ"
# The end of the name pattern for a function's mutants, and the status of a changed function
# that has none.
PATTERN_END = "__mutmut_*"
NO_MUTANT = "no mutant"


class UsageError(Exception):
    """A problem with the arguments or the repo setup, reported with exit code 2."""


def git(*args: str) -> str:
    result = subprocess.run(  # noqa: S603
        ["git", *args],  # noqa: S607
        cwd=REPO,
        capture_output=True,
        encoding="utf-8",
        check=False,
    )
    if result.returncode != 0:
        raise UsageError(f"git {' '.join(args)} failed:\n{result.stderr.strip()}")
    return result.stdout


def load_toml(path: Path) -> dict[str, Any]:
    with path.open("rb") as handle:
        return tomllib.load(handle)


def members() -> list[PurePosixPath]:
    """Return the folders mutmut runs from: the workspace members, then the repo root.

    The repo root's own `[tool.mutmut]` table covers the tooling in `scripts/`.
    """
    listed = load_toml(REPO / "pyproject.toml")["tool"]["uv"]["workspace"]["members"]
    return [*(PurePosixPath(str(member)) for member in listed), PurePosixPath(".")]


def mutmut_table(member: PurePosixPath) -> dict[str, Any]:
    """Return the member's `[tool.mutmut]` table, which says what mutmut mutates and where."""
    table = load_toml(REPO / member / "pyproject.toml").get("tool", {}).get("mutmut")
    if not isinstance(table, dict):
        raise UsageError(f"{member}/pyproject.toml has no [tool.mutmut] table. Add one.")
    return table


def source_of(member: PurePosixPath) -> PurePosixPath:
    """Return the folder mutmut mutates for a member: the first of its `source_paths`.

    mutmut guesses the folder when the table names none. The script needs to know it, to say
    which files a run covers, so a missing or malformed setting is a usage error.
    """
    paths = mutmut_table(member).get("source_paths")
    if not isinstance(paths, list) or not paths or not isinstance(paths[0], str):
        raise UsageError(
            f"{member}/pyproject.toml [tool.mutmut] needs source_paths, a list of folders. Add it."
        )
    return member / paths[0]


def member_of(path: PurePosixPath, listed: list[PurePosixPath]) -> PurePosixPath | None:
    """Return the member whose source folder holds the Python file, or None.

    A file in a `tests` folder is test code, never a target.
    """
    if path.suffix != ".py":
        return None
    for member in listed:
        source = source_of(member)
        if path.is_relative_to(source) and "tests" not in path.relative_to(source).parts:
            return member
    return None


def changed_lines(base: str) -> dict[PurePosixPath, set[int]]:
    """Map each changed Python file to the line numbers the diff adds or changes."""
    merge_base = git("merge-base", base, "HEAD").strip()
    # Each option pins the format parse_diff reads, whatever the user's git config says: file
    # names unquoted (git quotes a non-ASCII name by default), a `b/` prefix on the new side,
    # and git's own diff, never an external tool or a text conversion.
    diff = git(
        "-c",
        "core.quotepath=false",
        "diff",
        "--unified=0",
        "--no-color",
        "--no-renames",
        "--no-ext-diff",
        "--no-textconv",
        "--dst-prefix=b/",
        merge_base,
        "--",
        "*.py",
    )
    return parse_diff(diff)


def parse_diff(diff: str) -> dict[PurePosixPath, set[int]]:
    """Map each file in a `--unified=0` diff to the new-side line numbers of its hunks.

    A deletion maps to the lines on each side of the gap it left. The parser counts each hunk's
    lines, so an added line that looks like a header stays in its hunk, and it stops with a
    usage error at any line it cannot place, rather than skip a change.
    """
    lines: dict[PurePosixPath, set[int]] = {}
    current: PurePosixPath | None = None
    in_file = in_header = False
    old_left = new_left = 0
    rows = diff.split("\n")
    if rows[-1] == "":
        rows.pop()
    for line in rows:
        if old_left and line.startswith("-"):
            old_left -= 1
        elif new_left and line.startswith("+"):
            new_left -= 1
        elif in_file and line.startswith("\\ "):
            pass  # "\ No newline at end of file", about the line before it
        elif old_left or new_left:
            raise UsageError(f"git diff ended a hunk early, at: {line!r}")
        elif line.startswith("diff --git "):
            current, in_file, in_header = None, True, True
        elif in_header and line.startswith("+++ "):
            name = line[4:]
            if name.startswith("b/"):
                current = PurePosixPath(name[2:])
            elif name != "/dev/null":
                raise UsageError(f"git diff gave a file name the script cannot read: {name}")
        elif in_header and line.startswith(HEADER):
            pass
        elif in_file and (match := HUNK.match(line)):
            in_header = False
            old_left = int(match.group(1) or 1)
            start = int(match.group(2))
            new_left = int(match.group(3) or 1)
            # A hunk that only deletes adds no line: git gives the line before the gap as its
            # start. Keep that line and the one after, so the function the deletion was in is
            # still mutated. Taking a neighbour by mistake only runs extra mutants.
            added = range(start, start + new_left) if new_left else (start, start + 1)
            if current is not None:
                lines.setdefault(current, set()).update(added)
        else:
            raise UsageError(f"git diff printed a line the script cannot place: {line!r}")
    if old_left or new_left:
        raise UsageError("git diff ended in the middle of a hunk.")
    return lines


def functions(path: PurePosixPath) -> list[tuple[str, int, int]]:
    """Return (mutmut name, first line, last line) for each function mutmut can mutate.

    mutmut mutates top-level functions and the methods of top-level classes. Its names for them
    are `x_<function>` and `xǁ<class>ǁ<method>`. A decorator's lines count as the function's.
    """
    # From bytes, so the parser reads the file's encoding as Python would: UTF-8 by default.
    tree = ast.parse((REPO / path).read_bytes(), filename=str(path))
    found: list[tuple[str, int, int]] = []

    def span(node: ast.FunctionDef | ast.AsyncFunctionDef) -> tuple[int, int]:
        first = min([node.lineno, *(d.lineno for d in node.decorator_list)])
        return first, node.end_lineno or node.lineno

    for node in tree.body:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            found.append((f"x_{node.name}", *span(node)))
        elif isinstance(node, ast.ClassDef):
            for item in node.body:
                if isinstance(item, ast.FunctionDef | ast.AsyncFunctionDef):
                    name = f"x{SEPARATOR}{node.name}{SEPARATOR}{item.name}"
                    found.append((name, *span(item)))
    return found


def patterns_for(
    path: PurePosixPath, member: PurePosixPath, lines: set[int] | None
) -> tuple[list[str], list[int]]:
    """Return mutmut name patterns for a file, and its changed lines outside any function.

    Lines of None means the whole file.
    """
    # mutmut names a module from its path in the member, less a leading `src` folder, and drops
    # `__init__` from a package's name.
    parts = list(path.relative_to(member).with_suffix("").parts)
    if parts[0] == "src":
        parts.pop(0)
    prefix = ".".join(parts) + "."
    patterns: list[str] = []
    covered: set[int] = set()
    for name, first, last in functions(path):
        span = set(range(first, last + 1))
        hit = span if lines is None else lines & span
        if hit:
            patterns.append(f"{prefix}{name}{PATTERN_END}".replace(".__init__.", "."))
            covered |= hit
    return patterns, sorted((lines or set()) - covered)


def mutmut() -> list[str]:
    """Return the command for the mutmut in the workspace environment.

    Its console script, never `python -m mutmut`: on Windows mutmut starts every worker with the
    spawn method, which re-imports the main module, and `-m` leaves the workers nothing to import.
    """
    found = shutil.which("uv")
    if found is None:
        raise UsageError("uv is not installed. See the contributor guide.")
    return [found, "run", "--frozen", "mutmut"]


def mutmut_run(member: PurePosixPath, patterns: list[str], children: int) -> tuple[int, str]:
    """Run mutmut on the patterns from the member's folder.

    Return the exit code of `mutmut run` and the listing that `mutmut results` prints.
    """
    folder = REPO / member
    copies = (folder / str(mutmut_table(member).get("mutants_dir", "mutants"))).resolve()
    # The script deletes this folder before each run, so it must be mutmut's own, in the repo.
    if not copies.is_relative_to(REPO) or not copies.name.startswith("mutants"):
        raise UsageError(f"{member}: mutants_dir must be a folder named mutants* in the repo.")
    # UTF-8 mode, so mutmut prints the "ǁ" in a method's name on any console.
    env = dict(os.environ, PYTHONUTF8="1")
    if copies.exists():
        shutil.rmtree(copies)
    print(f"\n== mutmut in {member}: {len(patterns)} function(s)")
    # Out before mutmut's own output, which it writes straight to the console.
    sys.stdout.flush()
    command = [*mutmut(), "run", "--max-children", str(children), *patterns]
    run = subprocess.run(command, cwd=folder, env=env, check=False)  # noqa: S603
    listing = subprocess.run(  # noqa: S603
        [*mutmut(), "results", "--all", "true"],
        cwd=folder,
        env=env,
        capture_output=True,
        encoding="utf-8",
        check=False,
    )
    if listing.returncode != 0:
        raise UsageError(f"mutmut results failed in {member}:\n{listing.stderr.strip()}")
    return run.returncode, listing.stdout


def collect(
    member: PurePosixPath, patterns: list[str], returncode: int, listing: str
) -> dict[str, str]:
    """Return the status of each mutant in the listing that one of the patterns names.

    A pattern that names no mutant is a changed function mutmut left alone, such as one with a
    decorator other than staticmethod or classmethod, or one marked `# pragma: no mutate`. It
    comes back as the function's name with the status NO_MUTANT.
    """
    statuses: dict[str, str] = {}
    matched: set[str] = set()
    for line in listing.splitlines():
        match = RESULT.match(line)
        if not match:
            continue
        hits = {p for p in patterns if fnmatch.fnmatchcase(match.group(1), p)}
        if hits:
            matched |= hits
            statuses[f"{member}: {match.group(1)}"] = match.group(2).strip()
    if returncode != 0 and not any(s != "not checked" for s in statuses.values()):
        raise UsageError(f"mutmut run exited {returncode} in {member} and checked no mutant.")
    for pattern in patterns:
        if pattern not in matched:
            statuses[f"{member}: {pattern.removesuffix(PATTERN_END)}"] = NO_MUTANT
    return statuses


def targets_from(args: argparse.Namespace) -> dict[PurePosixPath, set[int] | None]:
    listed = members()
    targets: dict[PurePosixPath, set[int] | None] = {}
    if args.files:
        for name in args.files:
            resolved = Path(name).resolve()
            wrong = UsageError(f"{name} is not a Python source file that mutmut covers.")
            if not resolved.is_relative_to(REPO):
                raise wrong
            path = PurePosixPath(resolved.relative_to(REPO).as_posix())
            if member_of(path, listed) is None or not resolved.is_file():
                raise wrong
            targets[path] = None
        print(f"Scope: every function in {len(targets)} file(s).")
    else:
        for path, lines in changed_lines(args.base).items():
            if member_of(path, listed) is not None:
                targets[path] = lines
        print(f"Scope: each function with a line changed since {args.base}.")
    return targets


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Mutation testing for the changed Python source.")
    parser.add_argument("files", nargs="*", help="source files to mutate whole, instead of a diff")
    parser.add_argument("--base", default="origin/main", help="ref to diff against (origin/main)")
    parser.add_argument(
        "--max-children",
        type=int,
        default=max(1, (os.cpu_count() or 2) // 2),
        help="mutants tested at once (half the CPUs); lower it if mutants time out",
    )
    args = parser.parse_args(argv)
    # mutmut's method names hold "ǁ", which a Windows console or a redirect to a file may have no
    # character for in its code page.
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8")

    try:
        targets = targets_from(args)
        if not targets:
            print("No Python source that mutmut covers changed.")
            return 0
        listed = members()
        by_member: dict[PurePosixPath, list[str]] = {}
        for path, lines in sorted(targets.items()):
            member = member_of(path, listed)
            assert member is not None  # noqa: S101 - targets_from keeps member files only
            patterns, outside = patterns_for(path, member, lines)
            print(f"  {path}: {len(patterns)} function(s)")
            if outside:
                shown = ", ".join(map(str, outside))
                print(f"    lines outside any function, not mutated: {shown}")
            if patterns:
                by_member.setdefault(member, []).extend(patterns)
        if not by_member:
            print("No changed line is inside a function, so no mutant covers the change.")
            return 3
        statuses: dict[str, str] = {}
        for member, patterns in by_member.items():
            returncode, listing = mutmut_run(member, patterns, args.max_children)
            statuses.update(collect(member, patterns, returncode, listing))
    except UsageError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2

    empty = sorted(name for name, status in statuses.items() if status == NO_MUTANT)
    mutants = {name: status for name, status in statuses.items() if status != NO_MUTANT}
    counts = Counter(mutants.values())
    killed = sum(counts[status] for status in KILLED)
    missed = {name: status for name, status in mutants.items() if status not in KILLED}
    print()
    print(f"Mutants: {len(mutants)}  killed: {killed}  survived: {counts['survived']}")
    for status, number in sorted(counts.items()):
        print(f"  {status}: {number}")
    if empty:
        print()
        print("Changed functions with no mutant. mutmut skips a function with a decorator other")
        print("than staticmethod or classmethod, and one marked `# pragma: no mutate`:")
        for name in empty:
            print(f"  {name}")
    if missed:
        print()
        print("Not killed. To see one, run `uv run mutmut show <name>` in its member's folder.")
        if counts["timeout"]:
            print("A timeout can be a slow start, not a hang: rerun with a lower --max-children.")
        for name, status in sorted(missed.items()):
            print(f"  {name}: {status}")
        return 1
    if empty:
        return 3
    print("Every mutant was killed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
