"""Mutation testing for the changed Python source, through mutmut.

    python scripts/mutate.py                      # changes since origin/main
    python scripts/mutate.py --base main          # changes since another ref
    python scripts/mutate.py core/src/bulwark_core/scoring.py   # every function in these files

mutmut makes small changes, called mutants, to the source and runs the tests that reach each
changed line. A mutant the tests catch is killed. A mutant they miss survived: the tests do not
pin that line. This script runs mutmut on the source a change touched and exits non-zero when
any mutant is not killed.

The source is the `src/` folder of each workspace member that has a `[tool.mutmut]` table in its
own pyproject: today `core/` and `games/mindustry/adapter/`. mutmut handles one `src/` folder
per run, so the script runs it once per member, from that member's folder, against that
member's tests.

With a base ref, the script reads the diff from the merge base of that ref and HEAD, uncommitted
edits to tracked files included, and keeps each function that holds a changed line. mutmut
mutates functions and methods only, so a function is the finest scope it has. A changed line
outside every function is listed, and not mutated.

Each run starts from an empty copy folder (the member's `mutants_dir`), so no result is left
over from another branch.
mutmut runs the member's whole test suite once before it mutates anything, so even a small run
takes minutes. It is slow, so it is a command to run before opening a pull request, not a hook.

Exit codes: 0 when every mutant is killed; 1 when one survives or is not killed for any other
reason, a timeout included; 2 on a usage or setup error; 3 when changed source exists but no
mutant covers it.
"""

from __future__ import annotations

import argparse
import ast
import fnmatch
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
HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")
RESULT = re.compile(r"^\s+(\S+): (.+)$")
# mutmut's name for a method joins the class and the method with this character.
SEPARATOR = "ǁ"


class UsageError(Exception):
    """A problem with the arguments or the repo setup, reported with exit code 2."""


def git(*args: str) -> str:
    result = subprocess.run(  # noqa: S603
        ["git", *args],  # noqa: S607
        cwd=REPO,
        capture_output=True,
        text=True,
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
    """Return the workspace members, from the root pyproject."""
    workspace = load_toml(REPO / "pyproject.toml").get("tool", {})
    listed = workspace.get("uv", {}).get("workspace", {}).get("members", [])
    return [PurePosixPath(str(member)) for member in listed]


def member_of(path: PurePosixPath, listed: list[PurePosixPath]) -> PurePosixPath | None:
    """Return the member whose src/ folder holds the Python file, or None."""
    if path.suffix != ".py":
        return None
    for member in listed:
        if path.is_relative_to(member / "src"):
            return member
    return None


def changed_lines(base: str) -> dict[PurePosixPath, set[int]]:
    """Map each changed Python file to the line numbers the diff adds or changes."""
    merge_base = git("merge-base", base, "HEAD").strip()
    diff = git("diff", "--unified=0", "--no-color", "--no-renames", merge_base, "--", "*.py")
    lines: dict[PurePosixPath, set[int]] = {}
    current: PurePosixPath | None = None
    for line in diff.splitlines():
        if line.startswith("+++ "):
            name = line[4:]
            current = PurePosixPath(name[2:]) if name.startswith("b/") else None
            continue
        match = HUNK.match(line)
        if match and current is not None:
            start = int(match.group(1))
            count = int(match.group(2)) if match.group(2) is not None else 1
            lines.setdefault(current, set()).update(range(start, start + count))
    return {path: numbers for path, numbers in lines.items() if numbers}


def functions(path: PurePosixPath) -> list[tuple[str, int, int]]:
    """Return (mutmut name, first line, last line) for each function mutmut can mutate.

    mutmut mutates top-level functions and the methods of top-level classes. Its names for them
    are `x_<function>` and `xǁ<class>ǁ<method>`. A decorator's lines count as the function's.
    """
    tree = ast.parse((REPO / path).read_text(encoding="utf-8"), filename=str(path))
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
    parts = list(path.relative_to(member / "src").with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    prefix = ".".join(parts) + "." if parts else ""
    spans = functions(path)
    if lines is None:
        return [f"{prefix}{name}__mutmut_*" for name, _, _ in spans], []
    patterns: list[str] = []
    covered: set[int] = set()
    for name, first, last in spans:
        hit = lines.intersection(range(first, last + 1))
        if hit:
            patterns.append(f"{prefix}{name}__mutmut_*")
            covered |= hit
    return patterns, sorted(lines - covered)


def mutmut() -> list[str]:
    """Return the command for the mutmut in the workspace environment.

    Its console script, never `python -m mutmut`: on Windows mutmut starts every worker with the
    spawn method, which re-imports the main module, and `-m` leaves the workers nothing to import.
    """
    found = shutil.which("uv")
    if found is None:
        raise UsageError("uv is not installed. See the contributor guide.")
    return [found, "run", "--frozen", "mutmut"]


def run_mutmut(member: PurePosixPath, patterns: list[str], children: int) -> dict[str, str]:
    """Run mutmut on the patterns from the member's folder; return each mutant's status."""
    folder = REPO / member
    table = load_toml(folder / "pyproject.toml").get("tool", {}).get("mutmut")
    if not isinstance(table, dict):
        raise UsageError(f"{member}/pyproject.toml has no [tool.mutmut] table. Add one.")
    copies = (folder / str(table.get("mutants_dir", "mutants"))).resolve()
    # The script deletes this folder before each run, so it must be mutmut's own, in the repo.
    if not copies.is_relative_to(REPO) or not copies.name.startswith("mutants"):
        raise UsageError(f"{member}: mutants_dir must be a folder named mutants* in the repo.")
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    if copies.exists():
        shutil.rmtree(copies)
    print(f"\n== mutmut in {member}: {len(patterns)} function(s)", flush=True)
    command = [*mutmut(), "run", "--max-children", str(children), *patterns]
    run = subprocess.run(command, cwd=folder, env=env, check=False)  # noqa: S603
    listing = subprocess.run(  # noqa: S603
        [*mutmut(), "results", "--all", "true"],
        cwd=folder,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    if listing.returncode != 0:
        raise UsageError(f"mutmut results failed in {member}:\n{listing.stderr.strip()}")
    statuses: dict[str, str] = {}
    for line in listing.stdout.splitlines():
        match = RESULT.match(line)
        if match and any(fnmatch.fnmatchcase(match.group(1), p) for p in patterns):
            statuses[f"{member}: {match.group(1)}"] = match.group(2).strip()
    if run.returncode != 0 and not any(s != "not checked" for s in statuses.values()):
        raise UsageError(f"mutmut run exited {run.returncode} in {member} and checked no mutant.")
    return statuses


def targets_from(args: argparse.Namespace) -> dict[PurePosixPath, set[int] | None]:
    listed = members()
    targets: dict[PurePosixPath, set[int] | None] = {}
    if args.files:
        for name in args.files:
            path = PurePosixPath(Path(name).resolve().relative_to(REPO).as_posix())
            if member_of(path, listed) is None or not (REPO / path).is_file():
                raise UsageError(f"{name} is not a Python file in a workspace member's src/.")
            targets[path] = None
        print(f"Scope: every function in {len(targets)} file(s).")
    else:
        for path, lines in changed_lines(args.base).items():
            if member_of(path, listed) is not None:
                targets[path] = lines
        print(f"Scope: each function with a line changed since {args.base}.")
    return targets


def main() -> int:
    parser = argparse.ArgumentParser(description="Mutation testing for the changed Python source.")
    parser.add_argument("files", nargs="*", help="source files to mutate whole, instead of a diff")
    parser.add_argument("--base", default="origin/main", help="ref to diff against (origin/main)")
    parser.add_argument(
        "--max-children",
        type=int,
        default=max(1, (os.cpu_count() or 2) // 2),
        help="mutants tested at once (half the CPUs); lower it if mutants time out",
    )
    args = parser.parse_args()

    try:
        targets = targets_from(args)
        if not targets:
            print("No Python source in a workspace member's src/ changed.")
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
            statuses.update(run_mutmut(member, patterns, args.max_children))
    except UsageError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2

    counts = Counter(statuses.values())
    killed = sum(counts[status] for status in KILLED)
    missed = {name: status for name, status in statuses.items() if status not in KILLED}
    print()
    print(f"Mutants: {len(statuses)}  killed: {killed}  survived: {counts['survived']}")
    for status, number in sorted(counts.items()):
        print(f"  {status}: {number}")
    if not statuses:
        print("mutmut made no mutant in the changed functions.")
        return 3
    if missed:
        print()
        print("Not killed. To see one, run `uv run mutmut show <name>` in its member's folder.")
        if counts["timeout"]:
            print("A timeout can be a slow start, not a hang: rerun with a lower --max-children.")
        for name, status in sorted(missed.items()):
            print(f"  {name}: {status}")
        return 1
    print("Every mutant was killed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
