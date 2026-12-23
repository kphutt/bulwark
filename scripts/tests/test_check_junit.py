"""Tests for scripts/check_junit.py."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "check_junit.py"
spec = importlib.util.spec_from_file_location("check_junit_under_test", SCRIPT)
assert spec is not None
assert spec.loader is not None
script = importlib.util.module_from_spec(spec)
spec.loader.exec_module(script)

OK = '<testcase classname="a" name="p"/>'
SKIP = '<testcase classname="a" name="s"><skipped message="x"/></testcase>'
FAIL = '<testcase classname="a" name="f"><failure message="x"/></testcase>'
ERROR = '<testcase classname="a" name="e"><error message="x"/></testcase>'


def report(*cases: str) -> str:
    suite = f'<testsuite name="pytest">{"".join(cases)}</testsuite>'
    return f'<?xml version="1.0"?><testsuites>{suite}</testsuites>'


def run(tmp_path: Path, text: str | None) -> subprocess.CompletedProcess[str]:
    path = tmp_path / "junit.xml"
    if text is not None:
        path.write_text(text, encoding="utf-8")
    command = [sys.executable, "-I", str(SCRIPT), str(path)]
    return subprocess.run(command, capture_output=True, text=True, check=False)  # noqa: S603


USAGE = "usage: check_junit.py <report.xml>\n"
UNREADABLE = "The test report is missing or cannot be read.\n"


def test_passed_tests_pass_and_are_counted(tmp_path: Path) -> None:
    done = run(tmp_path, report(OK, OK))
    assert done.returncode == 0
    assert done.stdout == "Integration tests ran: 2 passed, 0 skipped.\n"


def test_one_passed_test_is_enough(tmp_path: Path) -> None:
    path = tmp_path / "junit.xml"
    path.write_text(report(OK), encoding="utf-8")
    assert script.main([str(path)]) == 0


@pytest.mark.parametrize(
    ("text", "message"),
    [
        (report(), "Not every test ran: 0 passed, 0 skipped, 0 failed.\n"),
        (report(SKIP), "Not every test ran: 0 passed, 1 skipped, 0 failed.\n"),
        (report(OK, SKIP), "Not every test ran: 1 passed, 1 skipped, 0 failed.\n"),
        (report(OK, FAIL), "Not every test ran: 1 passed, 0 skipped, 1 failed.\n"),
        (report(OK, ERROR), "Not every test ran: 1 passed, 0 skipped, 1 failed.\n"),
        (report(FAIL), "Not every test ran: 0 passed, 0 skipped, 1 failed.\n"),
        ("not xml", UNREADABLE),
        ("", UNREADABLE),
        (None, UNREADABLE),
    ],
)
def test_anything_but_passed_tests_fails(tmp_path: Path, text: str | None, message: str) -> None:
    done = run(tmp_path, text)
    assert done.returncode == 1
    assert done.stdout == ""
    assert done.stderr == message


def test_counts() -> None:
    assert script.counts(report(OK, SKIP, FAIL, SKIP, ERROR, OK, OK)) == (3, 2, 2)


@pytest.mark.parametrize("args", [[], ["a", "b"]])
def test_wrong_arguments_fail(args: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    assert script.main(args) == 1
    assert capsys.readouterr().err == USAGE
