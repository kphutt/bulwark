"""Fail unless a pytest JUnit report shows that the integration tests ran, for the workflow.

    python scripts/check_junit.py <report.xml> <minimum>

pytest exits 0 when it runs no test: with `--collect-only` in its options, or when every test is
skipped. It also exits 0 when a `-k`, a `--deselect` or a conftest.py hook drops most of the tests,
and a dropped test is not in the report. With `--setup-plan` or `--setup-only` it runs no test body,
yet the report lists every test, and none as failed. This reads the report and exits 1 unless at
least <minimum> tests passed, every file in EXPECTED_FILES has a passed test outside a class, pytest
counted at least as many results as tests, no two passed tests share both their class name and test
name, and none failed, errored or was skipped. pytest makes the ids differ within one `parametrize`,
and a passed subtest adds no entry. But ids joined across stacked decorators, or dotted file paths
such as `t/a/test_x.py` and `t/a.test_x.py`, can still match, and then this fails an honest run
until the tests get different ids or names. A file named twice with `--keep-duplicates`, or a hook,
also lists a pair twice. Without this check, the minimum would not mean that many different tests
ran. No test is skipped today, so a skip means a test that did not run: fix it or make this check
allow it. The workflow sets the minimum, a little under the real count, so the loss of a few
tests can still pass while each file keeps one. On success it prints one line with the counts and
the minimum, for the job summary. It gives a missing file's place in EXPECTED_FILES, not its name,
because the runner reads commands from a step's output. It does name a repeated test, class name
first, and that holds its file's path. The name is `repr` of the text, so it stays on one line,
with the runner's older `##[` command start escaped, cut to NAME_LIMIT characters, and put after
fixed text. So a name cannot start a command or flood the log.

It cannot stop code in the pull request from faking the report, since that code runs in the same
job. Read every change to any code or configuration the job runs. The comment on the workflow's last
step has examples.
"""

from __future__ import annotations

import collections
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

# Every integration test file, in sorted order. Unit tests fail when this list differs from the
# test_*_integration.py files in the repo, or from the files where pytest finds the mark. It is
# written out here, and not read from the disk, so a pull request that removes a test file must also
# change this gate path.
EXPECTED_FILES = (
    "games/mindustry/adapter/tests/test_adapter_integration.py",
    "games/mindustry/adapter/tests/test_agents_integration.py",
    "games/mindustry/adapter/tests/test_belts_integration.py",
    "games/mindustry/adapter/tests/test_bridge_integration.py",
    "games/mindustry/adapter/tests/test_game_over_integration.py",
    "games/mindustry/adapter/tests/test_history_integration.py",
    "games/mindustry/adapter/tests/test_lookup_integration.py",
    "games/mindustry/adapter/tests/test_pathing_integration.py",
    "games/mindustry/adapter/tests/test_place_integration.py",
    "games/mindustry/adapter/tests/test_proximity_refusal_integration.py",
    "games/mindustry/adapter/tests/test_recorded_run_integration.py",
    "games/mindustry/adapter/tests/test_remove_rotate_integration.py",
    "games/mindustry/adapter/tests/test_repeat_integration.py",
    "games/mindustry/adapter/tests/test_reset_integration.py",
    "games/mindustry/adapter/tests/test_reset_refusal_integration.py",
    "games/mindustry/adapter/tests/test_scoring_integration.py",
)

# How many repeated tests the failure message names.
SHOWN = 3
# The most characters of one repeated test's name that the message prints, after repr.
NAME_LIMIT = 200


def read(report: str) -> tuple[list[tuple[str, str]], int, int, int]:
    """Return each passed test's classname and name, and three counts.

    The counts are the skipped tests, the failed or errored ones, and the results.

    The count of results is the suite's `tests` attribute. pytest adds one to it for each
    test it called that did not fail, and one for a failure, an error or a skip. A test that was
    only set up adds none, but still gets a testcase that looks like a passed one. Each subtest adds
    one too, so an honest run can have more results than tests, never fewer. These are totals, so
    the extra results of subtests can make up for a test with no result. With `--trace`, a test adds
    one though its body never ran. So the workflow names a debugger that makes such a test fail,
    and asks for the plugin that reads that name.
    """
    root = ET.fromstring(report)  # noqa: S314
    passed = []
    skipped = failed = 0
    for case in root.iter("testcase"):
        if case.find("failure") is not None or case.find("error") is not None:
            failed += 1
        elif case.find("skipped") is not None:
            skipped += 1
        else:
            passed.append((str(case.get("classname")), str(case.get("name"))))
    counted = sum(int(str(suite.get("tests"))) for suite in root.iter("testsuite"))
    return passed, skipped, failed, counted


def repeated(passed: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Return each classname and name pair that more than one passed test has, in sorted order."""
    return sorted(pair for pair, times in collections.Counter(passed).items() if times > 1)


def places_without_a_pass(passed: list[tuple[str, str]]) -> list[int]:
    """Return the places in EXPECTED_FILES, counted from 1, of the files with no passed test.

    By default, pytest's report has no file attribute. A test's classname is its file's path from
    the repo root, with dots for slashes and no .py. For a test in a class, a dot and the class
    follow. Such a test does not count here, because a file in a folder named like the listed file
    can have the same classname. So each listed file needs a passed test outside a class.
    """
    classes = {classname for classname, _ in passed}
    places = []
    for place, path in enumerate(EXPECTED_FILES, start=1):
        if path.removesuffix(".py").replace("/", ".") not in classes:
            places.append(place)
    return places


def printable(classname: str, name: str) -> str:
    """Return a test's name for the message: on one line, safe in a log, and cut short.

    repr keeps it on one line, so it cannot start a workflow command with `::`. The runner also
    reads the older `##[` anywhere in a line, so that is escaped. The cut comes last, so it cannot
    bring either back, and what it cuts is the escaped text.
    """
    text = repr(f"{classname}::{name}").replace("##[", "##\\x5b")
    return text if len(text) <= NAME_LIMIT else text[:NAME_LIMIT] + "..."


def main(args: list[str]) -> int:
    # A minimum of 0, or one that is not a number, would let an empty run pass.
    if len(args) != 2 or not re.fullmatch("[1-9][0-9]*", args[1]):
        sys.stderr.write("usage: check_junit.py <report.xml> <minimum passed tests, 1 or more>\n")
        return 1
    minimum = int(args[1])
    try:
        names, skipped, failed, counted = read(Path(args[0]).read_text(encoding="utf-8"))
    except (OSError, ValueError, ET.ParseError):
        sys.stderr.write("The test report is missing or cannot be read.\n")
        return 1
    passed = len(names)
    if skipped or failed:
        sys.stderr.write(
            f"Not every test ran: {passed} passed, {skipped} skipped, {failed} failed.\n"
        )
        return 1
    # More results than tests is allowed, because each subtest adds one.
    if counted < passed:
        sys.stderr.write(
            f"pytest did not run every test: the report lists {passed} tests as passed, but "
            f"pytest counted {counted} results. An option such as --setup-plan does this. Look "
            "for one in pytest's settings files and in PYTEST_ADDOPTS.\n"
        )
        return 1
    places = places_without_a_pass(names)
    again = repeated(names)
    if passed < minimum:
        sys.stderr.write(
            f"Too few tests ran: {passed} passed, and the minimum is {minimum}. If tests were "
            "removed on purpose, lower the minimum in .github/workflows/integration.yml.\n"
        )
    if places:
        sys.stderr.write(
            f"No test outside a class passed in {len(places)} of the {len(EXPECTED_FILES)} "
            "expected test files. Their places in EXPECTED_FILES in scripts/check_junit.py, "
            f"counted from 1: {', '.join(map(str, places))}. If a file was removed on purpose, "
            "take it off that list.\n"
        )
    if again:
        shown = ", ".join(printable(classname, name) for classname, name in again[:SHOWN])
        more = f", and {len(again) - SHOWN} more" if len(again) > SHOWN else ""
        sys.stderr.write(
            f"{len(again)} tests passed more than once under the same class name and test name, "
            f"so the count does not mean that many different tests ran: {shown}{more}. "
            "If the run is honest, give those tests different ids or file names.\n"
        )
    if passed < minimum or places or again:
        return 1
    sys.stdout.write(
        f"Integration tests ran: {passed} passed, 0 skipped. The minimum is {minimum} passed. "
        f"Each of the {len(EXPECTED_FILES)} expected test files had a passed test.\n"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
