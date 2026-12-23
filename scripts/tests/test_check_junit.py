"""Tests for scripts/check_junit.py."""

from __future__ import annotations

import importlib.util
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "check_junit.py"
spec = importlib.util.spec_from_file_location("check_junit_under_test", SCRIPT)
assert spec is not None
assert spec.loader is not None
script = importlib.util.module_from_spec(spec)
spec.loader.exec_module(script)

FILES: tuple[str, ...] = script.EXPECTED_FILES


def passed_in(path: str, group: str = "") -> str:
    """A passed test as pytest reports it: the file's path with dots, then any test class."""
    module = path.removesuffix(".py").replace("/", ".")
    return f'<testcase classname="{module}{group}" name="p"/>'


# One passed test in every expected file, so only the thing a test adds or removes can fail.
EVERY = [passed_in(path) for path in FILES]
ALL = len(FILES)
OK = '<testcase classname="a" name="p"/>'
SKIP = '<testcase classname="a" name="s"><skipped message="x"/></testcase>'
FAIL = '<testcase classname="a" name="f"><failure message="x"/></testcase>'
ERROR = '<testcase classname="a" name="e"><error message="x"/></testcase>'


def report(*cases: str) -> str:
    suite = f'<testsuite name="pytest">{"".join(cases)}</testsuite>'
    return f'<?xml version="1.0"?><testsuites>{suite}</testsuites>'


def run(tmp_path: Path, text: str | None, minimum: str = "1") -> subprocess.CompletedProcess[str]:
    path = tmp_path / "junit.xml"
    if text is not None:
        path.write_text(text, encoding="utf-8")
    command = [sys.executable, "-I", str(SCRIPT), str(path), minimum]
    return subprocess.run(command, capture_output=True, text=True, check=False)  # noqa: S603


USAGE = "usage: check_junit.py <report.xml> <minimum passed tests, 1 or more>\n"
UNREADABLE = "The test report is missing or cannot be read.\n"


def test_passed_tests_pass_and_are_counted(tmp_path: Path) -> None:
    done = run(tmp_path, report(*EVERY, OK))
    assert done.returncode == 0
    assert done.stderr == ""
    assert done.stdout == (
        f"Integration tests ran: {ALL + 1} passed, 0 skipped. The minimum is 1 passed. "
        f"Each of the {ALL} expected test files had a passed test.\n"
    )


def too_few(passed: int, minimum: int) -> str:
    return (
        f"Too few tests ran: {passed} passed, and the minimum is {minimum}. If tests were removed "
        "on purpose, lower the minimum in .github/workflows/integration.yml.\n"
    )


def no_pass(*positions: int) -> str:
    return (
        f"No test passed in {len(positions)} of the {ALL} expected test files. Their places in "
        f"EXPECTED_FILES in scripts/check_junit.py, counted from 1: "
        f"{', '.join(map(str, positions))}. If a file was removed on purpose, take it off that "
        "list.\n"
    )


@pytest.mark.parametrize(("extra", "code"), [(9, 1), (10, 0), (11, 0)])
def test_fewer_passed_tests_than_the_minimum_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], extra: int, code: int
) -> None:
    path = tmp_path / "junit.xml"
    path.write_text(report(*EVERY, *[OK] * extra), encoding="utf-8")
    minimum = ALL + 10
    assert script.main([str(path), str(minimum)]) == code
    assert capsys.readouterr().err == ("" if code == 0 else too_few(ALL + extra, minimum))


@pytest.mark.parametrize("other", [SKIP, FAIL, ERROR])
def test_a_skipped_or_failed_test_fails_above_the_minimum(tmp_path: Path, other: str) -> None:
    done = run(tmp_path, report(*EVERY, other), "2")
    assert done.returncode == 1
    assert done.stderr.startswith(f"Not every test ran: {ALL} passed, ")


@pytest.mark.parametrize(
    ("text", "message"),
    [
        (report(), too_few(0, 1) + no_pass(*range(1, ALL + 1))),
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


def test_read_sorts_the_tests_by_result() -> None:
    other = '<testcase classname="b.C" name="p"/>'
    read = script.read(report(OK, SKIP, FAIL, SKIP, ERROR, other, OK))
    assert read == (["a", "b.C", "a"], 2, 2)


@pytest.mark.parametrize("position", range(1, ALL + 1))
def test_a_file_with_no_passed_test_fails_by_its_place_and_not_its_name(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], position: int
) -> None:
    others = EVERY[: position - 1] + EVERY[position:]
    path = tmp_path / "junit.xml"
    # Many passed tests in the other files do not make up for it.
    path.write_text(report(*others * 20), encoding="utf-8")
    assert script.main([str(path), "1"]) == 1
    out, err = capsys.readouterr()
    assert out == ""
    assert err == no_pass(position)
    assert Path(FILES[position - 1]).stem not in err


def test_every_file_with_no_passed_test_is_counted(tmp_path: Path) -> None:
    done = run(tmp_path, report(*EVERY[1:-1]))
    assert done.returncode == 1
    assert done.stdout == ""
    assert done.stderr == no_pass(1, ALL)


def test_a_file_with_only_a_skipped_test_fails(tmp_path: Path) -> None:
    skipped = EVERY[0].replace("/>", '><skipped message="x"/></testcase>')
    done = run(tmp_path, report(skipped, *EVERY[1:]))
    assert done.returncode == 1
    assert done.stderr == f"Not every test ran: {ALL - 1} passed, 1 skipped, 0 failed.\n"


def test_a_test_in_a_class_counts_for_its_file() -> None:
    read = script.read(report(*[passed_in(path, ".TestA.TestB") for path in FILES]))
    assert script.places_without_a_pass(read[0]) == []


@pytest.mark.parametrize(
    "case",
    [
        "<testcase/>",
        '<testcase classname="" name="p"/>',
        # The file's name in the wrong attribute, in another folder, and as the start of another.
        f'<testcase classname="a" name="{FILES[0]}" file="{FILES[0]}"/>',
        passed_in(f"other/{FILES[0]}"),
        passed_in(Path(FILES[0]).name),
        passed_in(FILES[0].replace("_integration.py", "_more_integration.py")),
        passed_in(FILES[0], "_more"),
    ],
)
def test_a_test_that_is_not_from_the_file_does_not_count_for_it(case: str) -> None:
    read = script.read(report(case, *EVERY[1:]))
    assert len(read[0]) == ALL
    assert script.places_without_a_pass(read[0]) == [1]


def test_the_list_matches_the_integration_test_files_in_the_repo() -> None:
    # Walks the disk and not git, because the mutation command's copy of the repo has no .git.
    # Folders that start with a dot, such as .venv, hold no file of ours.
    found = []
    for folder, folders, names in REPO.walk():
        folders[:] = [name for name in folders if not name.startswith(".")]
        found += [
            (folder / name).relative_to(REPO).as_posix()
            for name in names
            if re.fullmatch(r"test_.*_integration\.py", name)
        ]
    # In sorted order and each once, so a place in the list is easy to look up.
    assert list(FILES) == sorted(found)


def test_a_real_pytest_report_names_each_file_as_the_check_expects(tmp_path: Path) -> None:
    """Run stub files at the real paths, under the repo's own pytest settings."""
    shutil.copy(REPO / "pyproject.toml", tmp_path)
    for path in FILES:
        stub = tmp_path / path
        stub.parent.mkdir(parents=True, exist_ok=True)
        stub.write_text(
            "import pytest\npytestmark = pytest.mark.integration\ndef test_a(): pass\n",
            encoding="utf-8",
        )
    # The second file holds only a test in a class.
    (tmp_path / FILES[1]).write_text(
        "import pytest\n@pytest.mark.integration\nclass TestA:\n    def test_a(self): pass\n",
        encoding="utf-8",
    )
    junit = tmp_path / "junit.xml"

    def check(*options: str) -> tuple[int, str]:
        kept = {key: value for key, value in os.environ.items() if not key.startswith("PYTEST_")}
        command = [sys.executable, "-m", "pytest", "-m", "integration", f"--junitxml={junit}"]
        subprocess.run(  # noqa: S603
            [*command, *options], cwd=tmp_path, env=kept, capture_output=True, check=True
        )
        done = run(tmp_path, None)
        return done.returncode, done.stderr

    assert check() == (0, "")
    # A dropped file is not in the report at all, and pytest still exits 0.
    assert check(f"--ignore={FILES[1]}", f"--deselect={FILES[2]}") == (1, no_pass(2, 3))


@pytest.mark.parametrize(
    "args",
    [
        [],
        ["a"],
        ["a", "1", "b"],
        ["a", ""],
        ["a", "0"],
        ["a", "-1"],
        ["a", "1.5"],
        ["a", "1\n"],
        ["a", "x"],
    ],
)
def test_wrong_arguments_fail(args: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    assert script.main(args) == 1
    assert capsys.readouterr().err == USAGE
