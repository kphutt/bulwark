"""Tests for scripts/mutate.py that run no real mutmut.

Most tests build a small workspace in a temp folder, point the script at it, and replace git and
the mutmut run with fakes, so they check what the script decides from a diff and a mutmut listing.
The git tests run the real git, in a temp repo of their own.
"""

from __future__ import annotations

import io
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path, PurePosixPath
from typing import Any

import pytest

from scripts import mutate

SOURCE = """\
class Box:
    def __init__(self, size: int) -> None:
        self.size = size

    @property
    def big(self) -> bool:
        return self.size > 10


def guard(value: int) -> int:
    if value < 0:
        raise ValueError(value)
    return value * 2
"""
MODULE = PurePosixPath("pkg/src/pkg/mod.py")
TOOL = PurePosixPath("scripts/tool.py")
GUARD = "pkg.mod.x_guard__mutmut_*"
BIG = "pkg.mod.xǁBoxǁbig__mutmut_*"
TOOL_PATTERN = "scripts.tool.x_tool__mutmut_*"
PKG = PurePosixPath("pkg")
ROOT = PurePosixPath(".")


def write(root: Path, name: str | PurePosixPath, text: str) -> None:
    (root / name).parent.mkdir(parents=True, exist_ok=True)
    (root / name).write_text(text, encoding="utf-8")


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A workspace with one member, `pkg`, and the root's own table for `scripts/`."""
    root = tmp_path / "repo"
    write(root, MODULE, SOURCE)
    write(root, TOOL, "def tool() -> int:\n    return 1\n")
    write(root, "scripts/tests/test_tool.py", "def test_tool() -> None:\n    pass\n")
    write(
        root,
        "pyproject.toml",
        '[tool.uv.workspace]\nmembers = ["pkg"]\n\n[tool.mutmut]\nsource_paths = ["scripts"]\n',
    )
    write(root, "pkg/pyproject.toml", '[tool.mutmut]\nsource_paths = ["src"]\n')
    monkeypatch.setattr(mutate, "REPO", root)
    load = mutate.load_toml

    # The name is checked here because Windows and macOS find a file in any case.
    def load_toml(path: Path) -> dict[str, Any]:
        assert path.name == "pyproject.toml"
        return load(path)

    monkeypatch.setattr(mutate, "load_toml", load_toml)
    return root


Call = tuple[PurePosixPath, list[str], int]


def fake_git(diff: str, bases: list[str] | None = None) -> object:
    def git(*args: str) -> str:
        if args[0] == "merge-base":
            assert args[2] == "HEAD"
            if bases is not None:
                bases.append(args[1])
            return "base\n"
        return diff

    return git


def fake_run(calls: list[Call], listings: dict[PurePosixPath, str]) -> object:
    def run(member: PurePosixPath, patterns: list[str], children: int) -> tuple[int, str]:
        calls.append((member, patterns, children))
        return 0, listings.get(member, "")

    return run


def run_main(
    monkeypatch: pytest.MonkeyPatch,
    diff: str,
    listings: dict[PurePosixPath, str] | None = None,
    argv: list[str] | None = None,
) -> tuple[int, list[Call]]:
    calls: list[Call] = []
    monkeypatch.setattr(mutate, "git", fake_git(diff))
    monkeypatch.setattr(mutate, "mutmut_run", fake_run(calls, listings or {}))
    return mutate.main(["--max-children", "3", *(argv or [])]), calls


# --- main, from a diff to a verdict ------------------------------------------------------------


def test_a_deletion_inside_a_function_mutates_that_function(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # The new file lost two lines after line 10, inside guard(): a removed check, say.
    code, calls = run_main(monkeypatch, f"+++ b/{MODULE}\n@@ -11,2 +10,0 @@\n")

    assert calls == [(PKG, [GUARD], 3)]
    assert code == 3
    assert "  pkg: pkg.mod.x_guard\n" in capsys.readouterr().out


def test_a_deletion_outside_every_function_is_listed(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Two lines removed between the class and guard(), at new line 8.
    code, calls = run_main(monkeypatch, f"+++ b/{MODULE}\n@@ -9,2 +8,0 @@\n")

    assert (code, calls) == (3, [])
    assert capsys.readouterr().out == (
        "Scope: each function with a line changed since origin/main.\n"
        f"  {MODULE}: 0 function(s)\n"
        "    lines outside any function, not mutated: 8, 9\n"
        "No changed line is inside a function, so no mutant covers the change.\n"
    )


def test_the_report_counts_and_lists_every_mutant_not_killed(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Lines 7 (in big, which mutmut skips), 8 and 9 (between the two) and 12 (in guard).
    diff = f"+++ b/{MODULE}\n@@ -7 +7 @@\n@@ -0,0 +8,2 @@\n@@ -12 +12 @@\n"
    listing = (
        "    pkg.mod.x_guard__mutmut_1: killed\n"
        "    pkg.mod.x_guard__mutmut_2: survived\n"
        "    pkg.mod.x_guard__mutmut_3: timeout\n"
        "    pkg.mod.x_guard__mutmut_4: segfault\n"
        "    other.x_f__mutmut_1: survived\n"
    )

    code, calls = run_main(monkeypatch, diff, {PKG: listing})

    assert (code, calls) == (1, [(PKG, [BIG, GUARD], 3)])
    assert capsys.readouterr().out == (
        "Scope: each function with a line changed since origin/main.\n"
        f"  {MODULE}: 2 function(s)\n"
        "    lines outside any function, not mutated: 8, 9\n"
        "\n"
        "Mutants: 4  killed: 2  survived: 1\n"
        "  killed: 1\n"
        "  segfault: 1\n"
        "  survived: 1\n"
        "  timeout: 1\n"
        "\n"
        "Changed functions with no mutant. mutmut skips a function with a decorator other\n"
        "than staticmethod or classmethod, and one marked `# pragma: no mutate`:\n"
        "  pkg: pkg.mod.xǁBoxǁbig\n"
        "\n"
        "Not killed. To see one, run `uv run mutmut show <name>` in its member's folder.\n"
        "A timeout can be a slow start, not a hang: rerun with a lower --max-children.\n"
        "  pkg: pkg.mod.x_guard__mutmut_2: survived\n"
        "  pkg: pkg.mod.x_guard__mutmut_3: timeout\n"
    )


def test_a_survivor_without_a_timeout_gives_no_timeout_hint(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    listing = "    pkg.mod.x_guard__mutmut_1: survived\n"

    code, _ = run_main(monkeypatch, f"+++ b/{MODULE}\n@@ -12 +12 @@\n", {PKG: listing})

    assert code == 1
    assert capsys.readouterr().out.endswith(
        "Not killed. To see one, run `uv run mutmut show <name>` in its member's folder.\n"
        "  pkg: pkg.mod.x_guard__mutmut_1: survived\n"
    )


def test_a_changed_function_with_no_mutant_fails_and_is_named(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # mutmut skips a function with a decorator such as @property, so only guard() has mutants.
    diff = f"+++ b/{MODULE}\n@@ -7 +7 @@\n@@ -12 +12 @@\n"
    listing = "    pkg.mod.x_guard__mutmut_1: killed\n    pkg.mod.x_guard__mutmut_2: killed\n"

    code, calls = run_main(monkeypatch, diff, {PKG: listing})

    assert (code, calls) == (3, [(PKG, [BIG, GUARD], 3)])
    assert capsys.readouterr().out.endswith(
        "\n"
        "Mutants: 2  killed: 2  survived: 0\n"
        "  killed: 2\n"
        "\n"
        "Changed functions with no mutant. mutmut skips a function with a decorator other\n"
        "than staticmethod or classmethod, and one marked `# pragma: no mutate`:\n"
        "  pkg: pkg.mod.xǁBoxǁbig\n"
    )


def test_every_mutant_killed_passes_across_members(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # A member's change and a change to the repo's own tooling, run once each.
    diff = f"+++ b/{MODULE}\n@@ -12 +12 @@\n+++ b/{TOOL}\n@@ -2 +2 @@\n"
    listings = {
        PKG: "    pkg.mod.x_guard__mutmut_1: killed\n",
        ROOT: "    scripts.tool.x_tool__mutmut_1: caught by type check\n",
    }

    code, calls = run_main(monkeypatch, diff, listings)

    assert (code, calls) == (0, [(PKG, [GUARD], 3), (ROOT, [TOOL_PATTERN], 3)])
    assert capsys.readouterr().out == (
        "Scope: each function with a line changed since origin/main.\n"
        f"  {MODULE}: 1 function(s)\n"
        f"  {TOOL}: 1 function(s)\n"
        "\n"
        "Mutants: 2  killed: 2  survived: 0\n"
        "  caught by type check: 1\n"
        "  killed: 1\n"
        "Every mutant was killed.\n"
    )


def test_a_change_outside_the_covered_source_mutates_nothing(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    diff = "+++ b/scripts/tests/test_tool.py\n@@ -2 +2 @@\n+++ b/docs/x.py\n@@ -1 +1 @@\n"
    bases: list[str] = []
    monkeypatch.setattr(mutate, "git", fake_git(diff, bases))

    assert mutate.main(["--base", "main"]) == 0
    assert bases == ["main"]
    assert capsys.readouterr().out == (
        "Scope: each function with a line changed since main.\n"
        "No Python source that mutmut covers changed.\n"
    )


@pytest.mark.parametrize(("cpus", "children"), [(7, 3), (2, 1), (None, 1)])
def test_max_children_defaults_to_half_the_cpus(
    repo: Path, monkeypatch: pytest.MonkeyPatch, cpus: int | None, children: int
) -> None:
    calls: list[Call] = []
    monkeypatch.setattr(os, "cpu_count", lambda: cpus)
    monkeypatch.setattr(mutate, "git", fake_git(f"+++ b/{MODULE}\n@@ -12 +12 @@\n"))
    monkeypatch.setattr(mutate, "mutmut_run", fake_run(calls, {}))

    mutate.main([])

    assert calls == [(PKG, [GUARD], children)]


def test_the_help_describes_each_option(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("COLUMNS", "200")

    with pytest.raises(SystemExit):
        mutate.main(["--help"])

    out = capsys.readouterr().out
    for line in [
        r"Mutation testing for the changed Python source\.",
        r"  files\s+source files to mutate whole, instead of a diff",
        r"  --base BASE\s+ref to diff against \(origin/main\)",
        r"  --max-children MAX_CHILDREN\s+mutants tested at once \(half the CPUs\); "
        r"lower it if mutants time out",
    ]:
        assert re.search(f"^{line}$", out, re.MULTILINE), line


def test_a_method_name_prints_where_stdout_is_not_utf_8(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A Windows console or a redirect to a file can use a code page with no "ǁ" in it.
    out = io.TextIOWrapper(io.BytesIO(), encoding="cp1252")
    monkeypatch.setattr(sys, "stdout", out)

    code, _ = run_main(monkeypatch, f"+++ b/{MODULE}\n@@ -7 +7 @@\n")

    assert code == 3
    assert out.encoding == "utf-8"
    out.flush()
    assert "pkg.mod.xǁBoxǁbig".encode() in out.buffer.getvalue()


# --- file arguments ----------------------------------------------------------------------------


def test_a_whole_file_mutates_every_function_in_it(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls: list[Call] = []
    monkeypatch.setattr(mutate, "mutmut_run", fake_run(calls, {}))

    mutate.main(["--max-children", "2", str(repo / MODULE)])

    assert calls == [(PKG, ["pkg.mod.xǁBoxǁ__init____mutmut_*", BIG, GUARD], 2)]
    assert capsys.readouterr().out.startswith(
        f"Scope: every function in 1 file(s).\n  {MODULE}: 3 function(s)\n\n"
    )


@pytest.mark.parametrize(
    "name",
    [
        "pkg/src/pkg/missing.py",  # in a member's source, but not a file
        "pkg/setup.py",  # in a member, outside its source folder
        "scripts/tests/test_tool.py",  # a test file
        "pkg/src/pkg",  # a folder
    ],
)
def test_a_file_mutmut_does_not_cover_is_a_usage_error(
    repo: Path, name: str, capsys: pytest.CaptureFixture[str]
) -> None:
    write(repo, "pkg/setup.py", "def setup() -> None:\n    pass\n")

    assert mutate.main([str(repo / name)]) == 2
    assert capsys.readouterr() == (
        "",
        f"error: {repo / name} is not a Python source file that mutmut covers.\n",
    )


def test_a_file_outside_the_repo_is_a_usage_error(
    repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    outside = tmp_path / "other.py"
    outside.write_text("def f() -> None:\n    pass\n", encoding="utf-8")

    assert mutate.main([str(outside)]) == 2
    assert capsys.readouterr().err == (
        f"error: {outside} is not a Python source file that mutmut covers.\n"
    )


# --- the pieces --------------------------------------------------------------------------------


def test_members_are_the_workspace_then_the_root(repo: Path) -> None:
    assert mutate.members() == [PKG, ROOT]


@pytest.mark.parametrize(
    ("path", "member"),
    [
        (MODULE, PKG),
        (TOOL, ROOT),
        (PurePosixPath("pkg/src/pkg/tests/test_mod.py"), None),
        (PurePosixPath("scripts/tests/test_tool.py"), None),
        (PurePosixPath("pkg/src/pkg/data.toml"), None),
        (PurePosixPath("docs/x.py"), None),
    ],
)
def test_member_of_finds_the_member_whose_source_holds_the_file(
    repo: Path, path: PurePosixPath, member: PurePosixPath | None
) -> None:
    assert mutate.member_of(path, [PKG, ROOT]) == member


@pytest.mark.parametrize("text", ["", "[tool.other]\n"])
def test_a_member_without_a_mutmut_table_is_a_usage_error(repo: Path, text: str) -> None:
    write(repo, "pkg/pyproject.toml", text)

    with pytest.raises(mutate.UsageError) as error:
        mutate.source_of(PKG)
    assert str(error.value) == "pkg/pyproject.toml has no [tool.mutmut] table. Add one."


@pytest.mark.parametrize(
    "setting", ["", "source_paths = []\n", 'source_paths = "src"\n', "source_paths = [1]\n"]
)
def test_a_table_without_a_source_path_is_a_usage_error(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], setting: str
) -> None:
    # mutmut guesses the folder when the table names none, and a guess is no scope to report.
    write(repo, "pkg/pyproject.toml", f'[tool.mutmut]\nmutants_dir = "../mutants-pkg"\n{setting}')

    code, calls = run_main(monkeypatch, "", argv=[str(repo / MODULE)])

    assert (code, calls) == (2, [])
    assert capsys.readouterr().err == (
        "error: pkg/pyproject.toml [tool.mutmut] needs source_paths, a list of folders. Add it.\n"
    )


@pytest.mark.parametrize(
    ("diff", "lines"),
    [
        ("+++ b/a.py\n@@ -5 +5 @@\n", {"a.py": {5}}),  # no count means one line
        ("+++ b/a.py\n@@ -3,0 +4,2 @@\n", {"a.py": {4, 5}}),
        ("+++ b/a.py\n@@ -11,2 +10,0 @@\n", {"a.py": {10, 11}}),  # a deletion
        ("@@ -1 +1 @@\n+++ b/a.py\n", {}),  # a hunk before any file
        ("+++ b/a.py\n@@ -1 +1 @@\n+++ /dev/null\n@@ -1,3 +0,0 @@\n", {"a.py": {1}}),
    ],
)
def test_parse_diff_maps_each_file_to_its_new_side_lines(
    diff: str, lines: dict[str, set[int]]
) -> None:
    assert mutate.parse_diff(diff) == {PurePosixPath(k): v for k, v in lines.items()}


def test_a_package_init_is_named_by_its_package(repo: Path) -> None:
    write(repo, "pkg/src/pkg/__init__.py", "def setup() -> None:\n    pass\n")
    path = PurePosixPath("pkg/src/pkg/__init__.py")

    assert mutate.patterns_for(path, PKG, {2, 3}) == (["pkg.x_setup__mutmut_*"], [3])


def test_a_syntax_error_names_the_file(repo: Path) -> None:
    write(repo, "pkg/src/pkg/bad.py", "def broken(:\n")

    with pytest.raises(SyntaxError) as error:
        mutate.functions(PurePosixPath("pkg/src/pkg/bad.py"))
    assert error.value.filename == "pkg/src/pkg/bad.py"


@pytest.mark.parametrize(
    ("listing", "statuses"),
    [
        # A line that is not a result is skipped, and each pattern keeps its own matches.
        (
            "Header\n"
            "    pkg.mod.x_guard__mutmut_1:  killed \n"
            "    pkg.mod.x_f__mutmut_1: survived\n",
            {"pkg: pkg.mod.x_guard__mutmut_1": "killed", "pkg: pkg.mod.x_f__mutmut_1": "survived"},
        ),
        ("", {"pkg: pkg.mod.x_guard": "no mutant", "pkg: pkg.mod.x_f": "no mutant"}),
    ],
)
def test_collect_reads_the_status_of_each_mutant(listing: str, statuses: dict[str, str]) -> None:
    patterns = ["pkg.mod.x_guard__mutmut_*", "pkg.mod.x_f__mutmut_*"]

    assert mutate.collect(PKG, patterns, 0, listing) == statuses


def test_a_failed_run_that_checked_no_mutant_is_a_usage_error() -> None:
    listing = "    pkg.mod.x_f__mutmut_1: not checked\n"

    with pytest.raises(mutate.UsageError) as error:
        mutate.collect(PKG, ["pkg.mod.x_f__mutmut_*"], 1, listing)
    assert str(error.value) == "mutmut run exited 1 in pkg and checked no mutant."
    # A failed run that checked a mutant, and a clean run, are read as they are.
    assert mutate.collect(
        PKG,
        ["pkg.mod.x_f__mutmut_*"],
        1,
        listing + listing.replace("1: not checked", "2: survived"),
    ) == {"pkg: pkg.mod.x_f__mutmut_1": "not checked", "pkg: pkg.mod.x_f__mutmut_2": "survived"}
    assert mutate.collect(PKG, ["pkg.mod.x_f__mutmut_*"], 0, listing) == {
        "pkg: pkg.mod.x_f__mutmut_1": "not checked"
    }


# --- running mutmut, with a fake subprocess ----------------------------------------------------


class FakeSubprocess:
    def __init__(self, *results: subprocess.CompletedProcess[str]) -> None:
        self.results = list(results)
        self.calls: list[tuple[list[str], dict[str, Any]]] = []

    def __call__(self, command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        self.calls.append((command, kwargs))
        return self.results.pop(0)


def done(code: int, stdout: str = "", stderr: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess([], code, stdout, stderr)


@pytest.fixture
def uv(monkeypatch: pytest.MonkeyPatch) -> str:
    found = "/bin/uv"
    monkeypatch.setattr(shutil, "which", lambda name: found if name == "uv" else None)
    return found


def test_mutmut_runs_then_lists_its_results_from_the_member(
    repo: Path, uv: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    write(repo, "pkg/pyproject.toml", '[tool.mutmut]\nsource_paths = ["src"]\n')
    write(repo, "pkg/mutants/old.txt", "left from another run")
    # The script turns on UTF-8 mode itself, whatever the caller's environment says.
    monkeypatch.delenv("PYTHONUTF8", raising=False)
    fake = FakeSubprocess(done(1), done(0, "listing\n", "warning"))
    monkeypatch.setattr(subprocess, "run", fake)

    assert mutate.mutmut_run(PKG, ["a*", "b*"], 3) == (1, "listing\n")

    assert not (repo / "pkg/mutants").exists()
    env = dict(os.environ, PYTHONUTF8="1")
    folder = repo / "pkg"
    assert fake.calls == [
        (
            [uv, "run", "--frozen", "mutmut", "run", "--max-children", "3", "a*", "b*"],
            {"cwd": folder, "env": env, "check": False},
        ),
        (
            [uv, "run", "--frozen", "mutmut", "results", "--all", "true"],
            {
                "cwd": folder,
                "env": env,
                "capture_output": True,
                "encoding": "utf-8",
                "check": False,
            },
        ),
    ]
    assert capsys.readouterr().out == "\n== mutmut in pkg: 2 function(s)\n"


def test_mutmut_uses_the_mutants_dir_from_the_table(
    repo: Path, uv: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    write(
        repo,
        "pkg/pyproject.toml",
        '[tool.mutmut]\nsource_paths = ["src"]\nmutants_dir = "../mutants-pkg"\n',
    )
    write(repo, "pkg/mutants/keep.txt", "not this run's folder")
    monkeypatch.setattr(subprocess, "run", FakeSubprocess(done(0), done(0)))

    # The folder does not exist yet, which is fine.
    mutate.mutmut_run(PKG, ["a*"], 1)
    write(repo, "mutants-pkg/old.txt", "left from another run")
    monkeypatch.setattr(subprocess, "run", FakeSubprocess(done(0), done(0)))
    mutate.mutmut_run(PKG, ["a*"], 1)

    assert not (repo / "mutants-pkg").exists()
    assert (repo / "pkg/mutants/keep.txt").exists()


@pytest.mark.parametrize("folder", ["../../mutants", "build"])
def test_a_mutants_dir_the_script_must_not_delete_is_a_usage_error(
    repo: Path, uv: str, folder: str
) -> None:
    write(
        repo,
        "pkg/pyproject.toml",
        f'[tool.mutmut]\nsource_paths = ["src"]\nmutants_dir = "{folder}"\n',
    )

    with pytest.raises(mutate.UsageError) as error:
        mutate.mutmut_run(PKG, ["a*"], 1)
    assert str(error.value) == "pkg: mutants_dir must be a folder named mutants* in the repo."


def test_a_failed_results_listing_is_a_usage_error(
    repo: Path, uv: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(subprocess, "run", FakeSubprocess(done(0), done(1, "", " broken \n")))

    with pytest.raises(mutate.UsageError) as error:
        mutate.mutmut_run(PKG, ["a*"], 1)
    assert str(error.value) == "mutmut results failed in pkg:\nbroken"


def test_mutmut_without_uv_is_a_usage_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shutil, "which", lambda name: None)

    with pytest.raises(mutate.UsageError) as error:
        mutate.mutmut()
    assert str(error.value) == "uv is not installed. See the contributor guide."


def test_git_runs_in_the_repo_and_decodes_utf_8(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = FakeSubprocess(done(0, "out\n"), done(128, "", "fatal: no\n"))
    monkeypatch.setattr(subprocess, "run", fake)

    assert mutate.git("log", "-1") == "out\n"
    with pytest.raises(mutate.UsageError) as error:
        mutate.git("show", "x")

    kwargs = {"cwd": repo, "capture_output": True, "encoding": "utf-8", "check": False}
    assert fake.calls == [(["git", "log", "-1"], kwargs), (["git", "show", "x"], kwargs)]
    assert str(error.value) == "git show x failed:\nfatal: no"


# --- changed_lines, with the real git ----------------------------------------------------------


def git_in(root: Path, *args: str) -> str:
    return subprocess.run(  # noqa: S603
        ["git", *args],  # noqa: S607
        cwd=root,
        capture_output=True,
        encoding="utf-8",
        check=True,
    ).stdout


def commit(root: Path, branch: str, parent: str | None = None) -> None:
    """Commit the working tree to the branch, through plumbing that runs no hook."""
    git_in(root, "add", "--all")
    tree = git_in(root, "write-tree").strip()
    parents = ["-p", parent] if parent else []
    sha = git_in(root, "commit-tree", "--no-gpg-sign", tree, "-m", branch, *parents).strip()
    git_in(root, "update-ref", f"refs/heads/{branch}", sha)
    git_in(root, "symbolic-ref", "HEAD", f"refs/heads/{branch}")


def test_changed_lines_reads_the_diff_from_the_merge_base(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A git hook sets GIT_DIR and GIT_INDEX_FILE, which would send these commands to its repo.
    for name in [key for key in os.environ if key.startswith("GIT_")]:
        monkeypatch.delenv(name)
    for role in ["AUTHOR", "COMMITTER"]:
        monkeypatch.setenv(f"GIT_{role}_NAME", "Test")
        monkeypatch.setenv(f"GIT_{role}_EMAIL", "test@example.invalid")
    root = tmp_path / "git"
    root.mkdir()
    git_in(root, "init", "--quiet")
    # Colour on, as a user's config may set it, which the script must turn off.
    git_in(root, "config", "color.ui", "always")
    monkeypatch.setattr(mutate, "REPO", root)
    lines = "".join(f"line{n}\n" for n in range(1, 9))
    write(root, "a.py", lines)
    write(root, "old.py", "one\ntwo\nthree\n")
    write(root, "gone.py", "x\n")
    write(root, "notes.txt", "a\n")
    commit(root, "main")
    write(root, "a.py", lines.replace("line2", "LINE2"))
    (root / "old.py").rename(root / "new.py")
    (root / "gone.py").unlink()
    write(root, "notes.txt", "b\n")
    commit(root, "feature", git_in(root, "rev-parse", "main").strip())
    # An edit not yet committed counts too.
    write(root, "a.py", lines.replace("line2", "LINE2").replace("line7", "LINE7"))

    assert mutate.changed_lines("main") == {
        PurePosixPath("a.py"): {2, 7},
        # A renamed file is new on this side, so every line of it counts.
        PurePosixPath("new.py"): {1, 2, 3},
    }
