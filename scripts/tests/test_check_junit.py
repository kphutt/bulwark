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


def passed_in(path: str, after: str = "", name: str = "p") -> str:
    """A passed test as pytest reports it: the file's path with dots, then <after>."""
    module = path.removesuffix(".py").replace("/", ".")
    return f'<testcase classname="{module}{after}" name="{name}"/>'


# One passed test in every expected file, so only the thing a test adds or removes can fail.
EVERY = [passed_in(path) for path in FILES]
ALL = len(FILES)
OK = '<testcase classname="a" name="p"/>'
SKIP = '<testcase classname="a" name="s"><skipped message="x"/></testcase>'
FAIL = '<testcase classname="a" name="f"><failure message="x"/></testcase>'
ERROR = '<testcase classname="a" name="e"><error message="x"/></testcase>'


def more_ok(count: int) -> list[str]:
    """Passed tests that differ from OK and from each other."""
    return [f'<testcase classname="a" name="q{number}"/>' for number in range(count)]


def report(*cases: str, counted: int | None = None) -> str:
    """A report of these tests. By default its count of results matches them, as in a real run."""
    tests = len(cases) if counted is None else counted
    suite = f'<testsuite name="pytest" tests="{tests}">{"".join(cases)}</testsuite>'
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
        f"No test outside a class passed in {len(positions)} of the {ALL} expected test files. "
        f"Their places in EXPECTED_FILES in scripts/check_junit.py, counted from 1: "
        f"{', '.join(map(str, positions))}. If a file was removed on purpose, take it off that "
        "list.\n"
    )


@pytest.mark.parametrize(("extra", "code"), [(9, 1), (10, 0), (11, 0)])
def test_fewer_passed_tests_than_the_minimum_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], extra: int, code: int
) -> None:
    path = tmp_path / "junit.xml"
    path.write_text(report(*EVERY, *more_ok(extra)), encoding="utf-8")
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
        (report(OK).replace(' tests="1"', ""), UNREADABLE),
        (report(OK).replace(' tests="1"', ' tests="x"'), UNREADABLE),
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
    assert read == ([("a", "p"), ("b.C", "p"), ("a", "p")], 2, 2, 7)


def test_read_adds_up_the_results_of_every_suite() -> None:
    text = '<testsuites><testsuite tests="2"/><testsuite tests="3"/></testsuites>'
    assert script.read(text) == ([], 0, 0, 5)
    assert script.read("<testsuites/>") == ([], 0, 0, 0)


FIX = " If the run is honest, give those tests different ids or file names.\n"


def again(*tests: str, more: int = 0) -> str:
    """The message for repeated tests, each as classname::name."""
    shown = ", ".join(repr(test) for test in tests)
    tail = f", and {more} more" if more else ""
    return (
        f"{len(tests) + more} tests passed more than once under the same class name and test "
        f"name, so the count does not mean that many different tests ran: {shown}{tail}."
        f"{FIX}"
    )


def test_a_test_listed_twice_fails_and_is_named(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "junit.xml"
    path.write_text(report(*EVERY, OK, OK), encoding="utf-8")
    # The minimum counts the repeat, and without the check it would pass.
    assert script.main([str(path), str(ALL + 2)]) == 1
    out, err = capsys.readouterr()
    assert out == ""
    assert err == again("a::p")


def test_a_test_listed_three_times_is_named_once(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "junit.xml"
    path.write_text(report(*EVERY, OK, OK, OK), encoding="utf-8")
    assert script.main([str(path), "1"]) == 1
    assert capsys.readouterr().err == again("a::p")


def test_a_repeat_in_an_expected_file_fails(tmp_path: Path) -> None:
    done = run(tmp_path, report(*EVERY, EVERY[0]))
    assert done.returncode == 1
    assert done.stdout == ""
    assert done.stderr == again(f"{FILES[0].removesuffix('.py').replace('/', '.')}::p")


def test_a_repeat_fails_with_the_other_failures_too(tmp_path: Path) -> None:
    done = run(tmp_path, report(OK, OK), "5")
    assert done.returncode == 1
    assert done.stderr == too_few(2, 5) + no_pass(*range(1, ALL + 1)) + again("a::p")


def test_repeated_tests_are_named_in_order_up_to_three(tmp_path: Path) -> None:
    names = [f"r{number}" for number in range(5)]
    twice = [f'<testcase classname="a" name="{name}"/>' for name in names] * 2
    done = run(tmp_path, report(*EVERY, *reversed(twice)))
    assert done.returncode == 1
    assert done.stderr == again("a::r0", "a::r1", "a::r2", more=2)
    exactly = run(tmp_path, report(*EVERY, *twice[:3], *twice[5:8]))
    assert exactly.stderr == again("a::r0", "a::r1", "a::r2")


def test_tests_that_differ_in_either_name_are_not_a_repeat(tmp_path: Path) -> None:
    other_class = '<testcase classname="b" name="p"/>'
    other_name = '<testcase classname="a" name="q"/>'
    done = run(tmp_path, report(*EVERY, OK, other_class, other_name), str(ALL + 3))
    assert done.returncode == 0
    assert done.stderr == ""


def test_a_name_cannot_start_a_workflow_command(tmp_path: Path) -> None:
    sneaky = '<testcase classname="a" name="x&#10;::error::boom&#13;::warning::boom"/>'
    done = run(tmp_path, report(*EVERY, sneaky, sneaky))
    assert done.returncode == 1
    lines = done.stderr.splitlines()
    assert len(lines) == 1
    assert lines[0].startswith("1 tests passed more than once")


@pytest.mark.parametrize(("length", "cut"), [(195, False), (196, True)])
def test_a_long_repeated_name_is_cut_after_repr(tmp_path: Path, length: int, cut: bool) -> None:
    # The printed text is 'a::' + name, in quotes: the name has 5 characters beside its own.
    long = f'<testcase classname="a" name="{"n" * length}"/>'
    done = run(tmp_path, report(*EVERY, long, long))
    assert done.returncode == 1
    text = repr("a::" + "n" * length)
    expected = text[:200] + "..." if cut else text
    assert done.stderr.endswith(f": {expected}.{FIX}")
    assert done.stderr.count("...") == int(cut)
    huge = f'<testcase classname="a" name="{"n" * 100000}"/>'
    assert len(run(tmp_path, report(*EVERY, huge, huge)).stderr) < 1000


def test_a_cut_name_is_cut_after_its_escapes(tmp_path: Path) -> None:
    # repr turns each newline into 2 characters. Cut first, the name would print 400 of them.
    name = "&#10;" * 300
    long = f'<testcase classname="a" name="{name}"/>'
    done = run(tmp_path, report(*EVERY, long, long))
    expected = repr("a::" + "\n" * 300)[:200] + "..."
    assert done.stderr.endswith(f": {expected}.{FIX}")


def test_an_escaped_command_start_counts_toward_the_limit(tmp_path: Path) -> None:
    # Cut first, the name would print longer than the limit.
    long = f'<testcase classname="a" name="{"##[" * 100}"/>'
    done = run(tmp_path, report(*EVERY, long, long))
    expected = repr("a::" + "##[" * 100).replace("##[", "##\\x5b")[:200] + "..."
    assert done.stderr.endswith(f": {expected}.{FIX}")


@pytest.mark.parametrize("filler", [0, 1, script.NAME_LIMIT - 7, script.NAME_LIMIT - 6, 250])
def test_an_older_command_start_in_a_name_is_escaped(tmp_path: Path, filler: int) -> None:
    name = "n" * filler + "##[error]boom ###[warning]x"
    sneaky = f'<testcase classname="a" name="{name}"/>'
    done = run(tmp_path, report(*EVERY, sneaky, sneaky))
    assert done.returncode == 1
    assert "##[" not in done.stderr
    assert len(done.stderr.splitlines()) == 1


def test_an_older_command_start_is_escaped_where_it_is_printed(tmp_path: Path) -> None:
    sneaky = '<testcase classname="a" name="##[error]boom"/>'
    done = run(tmp_path, report(*EVERY, sneaky, sneaky))
    assert done.stderr == again("a::x").replace("'a::x'", "'a::##\\x5berror]boom'")


def test_repeated_and_places_helpers() -> None:
    assert script.repeated([("a", "p"), ("b", "p"), ("a", "p"), ("a", "p"), ("b", "p")]) == [
        ("a", "p"),
        ("b", "p"),
    ]
    assert script.repeated([("a", "p"), ("a", "q"), ("b", "p")]) == []
    assert script.repeated([]) == []


def not_run(listed: int, counted: int) -> str:
    return (
        f"pytest did not run every test: the report lists {listed} tests as passed, but "
        f"pytest counted {counted} results. An option such as --setup-plan does this. Look "
        "for one in pytest's settings files and in PYTEST_ADDOPTS.\n"
    )


# More results than tests is an honest run: pytest counts each subtest too.
@pytest.mark.parametrize(("counted", "code"), [(0, 1), (ALL - 1, 1), (ALL, 0), (ALL + 1, 0)])
def test_fewer_results_than_tests_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], counted: int, code: int
) -> None:
    path = tmp_path / "junit.xml"
    path.write_text(report(*EVERY, counted=counted), encoding="utf-8")
    assert script.main([str(path), "1"]) == code
    out, err = capsys.readouterr()
    assert (out == "") == (code == 1)
    assert err == ("" if code == 0 else not_run(ALL, counted))


@pytest.mark.parametrize("position", range(1, ALL + 1))
def test_a_file_with_no_passed_test_fails_by_its_place_and_not_its_name(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], position: int
) -> None:
    others = [path for place, path in enumerate(FILES, start=1) if place != position]
    path = tmp_path / "junit.xml"
    # Many passed tests in the other files do not make up for it.
    many = [passed_in(other, name=f"p{number}") for other in others for number in range(20)]
    path.write_text(report(*many), encoding="utf-8")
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
        # A test class, or a file in a folder with the listed file's name: the two look the same.
        passed_in(FILES[0], ".TestA"),
        passed_in(FILES[0], ".test_x"),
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


MARKED = "import pytest\npytestmark = pytest.mark.integration\ndef test_a(): pass\n"


def write(folder: Path, files: dict[str, str]) -> None:
    """Write a small repo that has this repo's own pytest settings."""
    shutil.copy(REPO / "pyproject.toml", folder)
    for path, text in files.items():
        (folder / path).parent.mkdir(parents=True, exist_ok=True)
        (folder / path).write_text(text, encoding="utf-8")


def start_pytest(
    folder: Path, *options: str, addopts: str = ""
) -> subprocess.CompletedProcess[str]:
    kept = {key: value for key, value in os.environ.items() if not key.startswith("PYTEST_")}
    env = kept | {"PYTEST_ADDOPTS": addopts}
    command = [sys.executable, "-m", "pytest", "-m", "integration", *options]
    return subprocess.run(  # noqa: S603
        command,
        cwd=folder,
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
    )


def run_pytest(folder: Path, *options: str, addopts: str = "") -> str:
    done = start_pytest(folder, *options, addopts=addopts)
    done.check_returncode()
    return done.stdout


def check_a_real_report(folder: Path, *options: str, addopts: str = "") -> tuple[int, str]:
    run_pytest(folder, f"--junitxml={folder / 'junit.xml'}", *options, addopts=addopts)
    done = run(folder, None)
    return done.returncode, done.stderr


def test_a_real_pytest_report_names_each_file_as_the_check_expects(tmp_path: Path) -> None:
    write(tmp_path, dict.fromkeys(FILES, MARKED))
    assert check_a_real_report(tmp_path) == (0, "")
    # A dropped file is not in the report at all, and pytest still exits 0.
    options = [f"--ignore={FILES[1]}", f"--deselect={FILES[2]}"]
    assert check_a_real_report(tmp_path, *options) == (1, no_pass(2, 3))


def add_to_settings(folder: Path, where: str, option: str) -> str:
    """Set pytest options in one place, and return what PYTEST_ADDOPTS must hold."""
    if where == "PYTEST_ADDOPTS":
        return option
    settings = (folder / "pyproject.toml").read_text(encoding="utf-8")
    start = "addopts = ["
    assert settings.count(start) == 1
    if where == "pyproject.toml":
        quoted = "".join(f'"{part}", ' for part in option.split())
        changed = settings.replace(start, start + quoted)
        (folder / where).write_text(changed, encoding="utf-8")
    else:
        text = f"[pytest]\naddopts = --import-mode=importlib {option}\nmarkers = integration: x\n"
        (folder / where).write_text(text, encoding="utf-8")
    return ""


PLACES = ["pyproject.toml", "pytest.ini", "PYTEST_ADDOPTS"]


@pytest.mark.parametrize("where", PLACES)
@pytest.mark.parametrize("option", ["--setup-plan", "--setup-only"])
def test_a_real_report_of_tests_that_were_only_set_up_fails(
    tmp_path: Path, option: str, where: str
) -> None:
    write(tmp_path, dict.fromkeys(FILES, MARKED))
    assert check_a_real_report(tmp_path) == (0, "")
    addopts = add_to_settings(tmp_path, where, option)
    # pytest exits 0, or check_a_real_report would raise.
    assert check_a_real_report(tmp_path, addopts=addopts) == (1, not_run(ALL, 0))


def test_a_real_report_with_a_test_listed_twice_fails(tmp_path: Path) -> None:
    write(tmp_path, dict.fromkeys(FILES, MARKED))
    # Naming a file twice, with this option, runs its tests twice. Each test is then in the report
    # twice, with the same class name and test name.
    options = ["--keep-duplicates", *FILES, FILES[0]]
    name = f"{FILES[0].removesuffix('.py').replace('/', '.')}::test_a"
    assert check_a_real_report(tmp_path, *options) == (1, again(name))
    # Without the repeat, the same files pass.
    assert check_a_real_report(tmp_path, "--keep-duplicates", *FILES) == (0, "")


def test_a_real_report_of_honest_runs_has_no_repeat(tmp_path: Path) -> None:
    body = (
        "import pytest\npytestmark = pytest.mark.integration\n"
        "@pytest.mark.parametrize('a', [1, 1])\ndef test_p(a): pass\n"
        "@pytest.mark.parametrize('a', [1, 1], ids=['same', 'same'])\ndef test_q(a): pass\n"
        "class TestC:\n    def test_p(self, subtests):\n"
        "        for number in range(2):\n"
        "            with subtests.test(): pass\n"
        "@pytest.fixture\ndef late():\n    yield\n"
        "def test_t(late): pass\n"
    )
    write(tmp_path, dict.fromkeys(FILES, MARKED) | {FILES[0]: body})
    assert check_a_real_report(tmp_path) == (0, "")


def test_a_real_report_with_subtests_passes(tmp_path: Path) -> None:
    subtests = (
        f"{MARKED}def test_b(subtests):\n"
        "    for number in range(3):\n"
        "        with subtests.test(number=number): pass\n"
    )
    write(tmp_path, dict.fromkeys(FILES, MARKED) | {FILES[0]: subtests})
    assert check_a_real_report(tmp_path) == (0, "")


# With these options, a test that would stop in a debugger fails. If the settings turn the
# debugging plugin off, pytest stops with an error.
WORKFLOW_OPTIONS = "-p debugging --pdbcls=builtins:no_debugger"
UNITTEST = f"{MARKED}import unittest\nclass TestB(unittest.TestCase):\n    def test_b(self): BODY\n"


def not_all_passed(passed: int, failed: int) -> str:
    return f"Not every test ran: {passed} passed, 0 skipped, {failed} failed.\n"


def check_with_the_workflows_options(folder: Path, addopts: str = "") -> tuple[int, int, str]:
    """Return pytest's exit code, then the check's exit code and its error text."""
    path = folder / "junit.xml"
    path.unlink(missing_ok=True)
    options = [*WORKFLOW_OPTIONS.split(), f"--junitxml={path}"]
    pytest_code = start_pytest(folder, *options, addopts=addopts).returncode
    done = run(folder, None)
    return pytest_code, done.returncode, done.stderr


@pytest.mark.parametrize("where", PLACES)
def test_trace_cannot_hide_a_failing_test_from_the_workflow(tmp_path: Path, where: str) -> None:
    # With no input to read, --trace stops each test at its first line and reports it as passed.
    # The report then looks like a real one. pytest starts the debugger for a unittest.TestCase
    # test in another way, so the first file has one of those too.
    failing = dict.fromkeys(FILES, MARKED.replace("pass", "assert False"))
    write(tmp_path, failing | {FILES[0]: UNITTEST.replace("BODY", "assert False")})
    addopts = add_to_settings(tmp_path, where, "--trace")
    assert check_a_real_report(tmp_path, addopts=addopts) == (0, "")
    expected = (pytest.ExitCode.TESTS_FAILED, 1, not_all_passed(0, ALL + 1))
    assert check_with_the_workflows_options(tmp_path, addopts) == expected


@pytest.mark.parametrize("where", PLACES)
@pytest.mark.parametrize(
    "plugins", ["-p _pytest.debugging", "-p no:debugging -p _pytest.debugging", "-p pdbtrace"]
)
def test_loading_the_debugging_plugin_again_does_not_bring_trace_back(
    tmp_path: Path, plugins: str, where: str
) -> None:
    write(tmp_path, dict.fromkeys(FILES, MARKED.replace("pass", "assert False")))
    addopts = add_to_settings(tmp_path, where, f"{plugins} --trace")
    pytest_code, code, error = check_with_the_workflows_options(tmp_path, addopts)
    assert pytest_code != 0
    assert (code, error) == (1, UNREADABLE)


@pytest.mark.parametrize("where", PLACES)
@pytest.mark.parametrize("capture", ["-s", "--capture=no", "--capture=tee-sys", "-p no:capture"])
def test_removing_the_debugging_plugin_does_not_bring_trace_back(
    tmp_path: Path, capture: str, where: str
) -> None:
    # Without its plugin, pytest ignores --pdbcls and starts the real debugger for a
    # unittest.TestCase test. Under pytest's default capture that fails, which hides the problem.
    write(
        tmp_path,
        dict.fromkeys(FILES, MARKED) | {FILES[0]: UNITTEST.replace("BODY", "assert False")},
    )
    addopts = add_to_settings(tmp_path, where, f"-p no:debugging --trace {capture}")
    pytest_code, code, error = check_with_the_workflows_options(tmp_path, addopts)
    assert pytest_code != 0
    assert (code, error) == (1, UNREADABLE)


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("pass", (pytest.ExitCode.OK, 0, "")),
        ("assert False", (pytest.ExitCode.TESTS_FAILED, 1, not_all_passed(ALL, 1))),
    ],
)
def test_the_workflows_options_let_a_unittest_test_run(
    tmp_path: Path, body: str, expected: tuple[int, int, str]
) -> None:
    write(tmp_path, dict.fromkeys(FILES, MARKED) | {FILES[0]: UNITTEST.replace("BODY", body)})
    assert check_with_the_workflows_options(tmp_path) == expected


@pytest.mark.parametrize("inside", ["test_x.py", "Testx_test.py", "TestA/test_x.py"])
def test_a_folder_with_the_name_of_a_missing_file_does_not_stand_in_for_it(
    tmp_path: Path, inside: str
) -> None:
    folder = FILES[1].removesuffix(".py")
    write(tmp_path, dict.fromkeys([FILES[0], f"{folder}/{inside}", *FILES[2:]], MARKED))
    assert check_a_real_report(tmp_path) == (1, no_pass(2))
    # The test in the folder did run, so its name in the report was not taken for the file.
    assert (tmp_path / "junit.xml").read_text(encoding="utf-8").count("<testcase ") == ALL


def files_with_the_mark(folder: Path) -> list[str]:
    """Ask pytest which files hold a test with the mark, so it counts however it is written."""
    listed = run_pytest(folder, "--collect-only", "-q")
    return sorted(set(re.findall(r"^(.+?\.py)::", listed, re.MULTILINE)))


def test_every_file_with_the_integration_mark_is_in_the_list() -> None:
    assert files_with_the_mark(REPO) == list(FILES)


def test_the_mark_is_found_however_it_is_written(tmp_path: Path) -> None:
    head = "import pytest\nfrom pytest import mark as m\n"
    marked = {
        "alias": f"{head}@m.integration\ndef test_a(): pass\n",
        "class": f"{head}@pytest.mark.integration\nclass TestA:\n    def test_a(self): pass\n",
        "decorator": f"{head}@pytest.mark.integration\ndef test_a(): pass\n",
        "hook": "def test_hook(): pass\n",
        "list": f"{head}pytestmark = [pytest.mark.integration]\ndef test_a(): pass\n",
        "param": f"{head}@pytest.mark.parametrize('a', [1, "
        "pytest.param(2, marks=pytest.mark.integration)])\ndef test_a(a): pass\n",
        "pytestmark": MARKED,
    }
    files = {f"scripts/tests/test_{name}.py": text for name, text in marked.items()}
    files["scripts/tests/test_a space.py"] = MARKED
    only_words = "# pytest.mark.integration\nMARK = 'pytest.mark.integration'\n"
    others = {
        "scripts/tests/test_words.py": f"{only_words}def test_integration(): pass\n",
        "scripts/tests/conftest.py": "def pytest_collection_modifyitems(items):\n"
        "    for item in items:\n"
        "        if item.name == 'test_hook':\n"
        "            item.add_marker('integration')\n",
    }
    write(tmp_path, files | others)
    assert files_with_the_mark(tmp_path) == sorted(files)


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
