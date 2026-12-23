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


def test_passed_tests_pass_and_are_counted(tmp_path: Path) -> None:
    done = run(tmp_path, report(OK, OK))
    assert done.returncode == 0
    assert done.stdout == "Integration tests ran: 2 passed, 0 skipped.\n"


@pytest.mark.parametrize(
    "text",
    [
        report(),
        report(SKIP),
        report(OK, SKIP),
        report(OK, FAIL),
        report(OK, ERROR),
        report(FAIL),
        "not xml",
        "",
        None,
    ],
)
def test_anything_but_passed_tests_fails(tmp_path: Path, text: str | None) -> None:
    done = run(tmp_path, text)
    assert done.returncode == 1
    assert done.stdout == ""
    assert "junit" not in done.stderr


def test_counts() -> None:
    assert script.counts(report(OK, SKIP, FAIL, ERROR, OK)) == (2, 1, 2)


def test_wrong_arguments_fail() -> None:
    assert script.main([]) == 1
    assert script.main(["a", "b"]) == 1
