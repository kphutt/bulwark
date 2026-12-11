"""Tests for scripts/mutate.py that run no real mutmut.

Each test builds a small workspace in a temp folder, points the script at it, and replaces git and
the mutmut run with fakes, so it checks what the script decides from a diff and a mutmut listing.
"""

from __future__ import annotations

import io
import sys
from pathlib import Path, PurePosixPath

import mutate
import pytest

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
GUARD = "pkg.mod.x_guard__mutmut_*"
BIG = "pkg.mod.xǁBoxǁbig__mutmut_*"


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "repo"
    (root / MODULE).parent.mkdir(parents=True)
    (root / MODULE).write_text(SOURCE, encoding="utf-8")
    (root / "pyproject.toml").write_text(
        '[tool.uv.workspace]\nmembers = ["pkg"]\n', encoding="utf-8"
    )
    monkeypatch.setattr(mutate, "REPO", root)
    return root


def fake_git(diff: str) -> object:
    def git(*args: str) -> str:
        return "base\n" if args[0] == "merge-base" else diff

    return git


def fake_run(calls: list[list[str]], listing: str) -> object:
    def run(member: PurePosixPath, patterns: list[str], children: int) -> tuple[int, str]:
        calls.append(patterns)
        return 0, listing

    return run


def test_a_deletion_inside_a_function_mutates_that_function(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # The new file lost two lines after line 10, inside guard(): a removed check, say.
    diff = f"+++ b/{MODULE}\n@@ -11,2 +10,0 @@\n"
    calls: list[list[str]] = []
    monkeypatch.setattr(mutate, "git", fake_git(diff))
    monkeypatch.setattr(mutate, "mutmut_run", fake_run(calls, ""))

    code = mutate.main([])

    assert calls == [[GUARD]]
    assert code != 0
    assert "x_guard" in capsys.readouterr().out


def test_a_deletion_outside_every_function_is_listed(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Two lines removed between the class and guard(), at new line 8.
    diff = f"+++ b/{MODULE}\n@@ -9,2 +8,0 @@\n"
    monkeypatch.setattr(mutate, "git", fake_git(diff))
    monkeypatch.setattr(mutate, "mutmut_run", fake_run([], ""))

    code = mutate.main([])

    assert code == 3
    assert "lines outside any function, not mutated: 8" in capsys.readouterr().out


def test_a_changed_function_with_no_mutant_fails_and_is_named(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # mutmut skips a function with a decorator such as @property, so only guard() has mutants.
    diff = f"+++ b/{MODULE}\n@@ -7 +7 @@\n@@ -12 +12 @@\n"
    listing = "    pkg.mod.x_guard__mutmut_1: killed\n    pkg.mod.x_guard__mutmut_2: killed\n"
    calls: list[list[str]] = []
    monkeypatch.setattr(mutate, "git", fake_git(diff))
    monkeypatch.setattr(mutate, "mutmut_run", fake_run(calls, listing))

    code = mutate.main([])

    assert calls == [[BIG, GUARD]]
    assert code == 3
    out = capsys.readouterr().out
    assert "no mutant" in out
    assert "pkg: pkg.mod.xǁBoxǁbig\n" in out
    assert "Every mutant was killed" not in out


def test_every_mutant_killed_passes(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    diff = f"+++ b/{MODULE}\n@@ -12 +12 @@\n"
    listing = "    pkg.mod.x_guard__mutmut_1: killed\n"
    monkeypatch.setattr(mutate, "git", fake_git(diff))
    monkeypatch.setattr(mutate, "mutmut_run", fake_run([], listing))

    assert mutate.main([]) == 0


def test_a_file_outside_the_repo_is_a_usage_error(
    repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    outside = tmp_path / "other.py"
    outside.write_text("def f() -> None:\n    pass\n", encoding="utf-8")

    assert mutate.main([str(outside)]) == 2
    assert "is not a Python file" in capsys.readouterr().err


def test_a_method_name_prints_where_stdout_is_not_utf_8(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A Windows console or a redirect to a file can use a code page with no "ǁ" in it.
    out = io.TextIOWrapper(io.BytesIO(), encoding="cp1252")
    diff = f"+++ b/{MODULE}\n@@ -7 +7 @@\n"
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(mutate, "git", fake_git(diff))
    monkeypatch.setattr(mutate, "mutmut_run", fake_run([], ""))

    assert mutate.main([]) == 3
    out.flush()
    assert "pkg.mod.xǁBoxǁbig".encode() in out.buffer.getvalue()
