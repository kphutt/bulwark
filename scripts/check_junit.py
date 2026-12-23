"""Fail unless a pytest JUnit report shows enough passed tests, for the integration workflow.

    python scripts/check_junit.py <report.xml> <minimum>

pytest exits 0 when it runs no test: with `--collect-only` in its options, or when every test is
skipped. It also exits 0 when a `-k`, a `--deselect` or a conftest.py hook drops most of the tests,
and a dropped test is not in the report. This reads the report and exits 1 unless at least <minimum>
tests passed and none failed, errored or was skipped. No test is skipped today, so a skip means a
test that did not run: fix it or make this check allow it. The workflow sets the minimum, a little
under the real count, so a small loss, even of whole small test files, can still pass. On success it
prints one line with the counts and the minimum, for the job summary. It prints no test name or file
name, because the runner reads commands from a step's output.

It cannot stop code in the pull request from faking the report, since that code runs in the same
job. Read every change to any code or configuration the job runs. The comment on the workflow's last
step has examples.
"""

from __future__ import annotations

import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path


def counts(report: str) -> tuple[int, int, int]:
    """Return the passed, skipped and failed-or-errored test counts of a JUnit report."""
    root = ET.fromstring(report)  # noqa: S314
    passed = skipped = failed = 0
    for case in root.iter("testcase"):
        if case.find("failure") is not None or case.find("error") is not None:
            failed += 1
        elif case.find("skipped") is not None:
            skipped += 1
        else:
            passed += 1
    return passed, skipped, failed


def main(args: list[str]) -> int:
    # A minimum of 0, or one that is not a number, would let an empty run pass.
    if len(args) != 2 or not re.fullmatch("[1-9][0-9]*", args[1]):
        sys.stderr.write("usage: check_junit.py <report.xml> <minimum passed tests, 1 or more>\n")
        return 1
    minimum = int(args[1])
    try:
        passed, skipped, failed = counts(Path(args[0]).read_text(encoding="utf-8"))
    except (OSError, ValueError, ET.ParseError):
        sys.stderr.write("The test report is missing or cannot be read.\n")
        return 1
    if skipped or failed:
        sys.stderr.write(
            f"Not every test ran: {passed} passed, {skipped} skipped, {failed} failed.\n"
        )
        return 1
    if passed < minimum:
        sys.stderr.write(
            f"Too few tests ran: {passed} passed, and the minimum is {minimum}. If tests were "
            "removed on purpose, lower the minimum in .github/workflows/integration.yml.\n"
        )
        return 1
    sys.stdout.write(
        f"Integration tests ran: {passed} passed, 0 skipped. The minimum is {minimum} passed.\n"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
