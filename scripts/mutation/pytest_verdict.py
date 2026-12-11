"""Run pytest on one poodle mutant, and exit 1 only when the tests caught it.

poodle counts exit 1 as caught, exit 0 as missed, and any other exit as caught with an error.
pytest exits 1 when a test fails and 2 when collection stops, which is how a mutant that
breaks the import shows, so both become 1. Any other pytest exit (an internal error, a usage
error, no tests collected) did not catch the mutant, so it becomes 3, which mutate.py reports
as not killed, and which fails poodle's run with no mutant.

It runs in poodle's copy of the checkout, and mutate.py names two paths, relative to that
copy, in the environment: MUTATE_IMPORT_ROOT, the folder the mutated file imports from,
which goes first on the import path, and MUTATE_MODULE, the mutated file. When the tests
loaded that file from outside the copy, such as from an editable install that points at the
working tree, they tested the unmutated file, so that is not caught either: exit 3.
"""

import os
import sys
from pathlib import Path

import pytest

CAUGHT = (pytest.ExitCode.TESTS_FAILED, pytest.ExitCode.INTERRUPTED)
NOT_CAUGHT = "not a test failure"
MODULE, IMPORT_ROOT = "MUTATE_MODULE", "MUTATE_IMPORT_ROOT"


def verdict(code: int) -> int:
    if code in CAUGHT:
        return 1
    if code:
        print(f"pytest exit {int(code)}: {NOT_CAUGHT}")
        return 3
    return 0


def loaded_outside(module: str, copy: Path) -> list[str]:
    """Each loaded file whose path ends with `module` but lies outside `copy`.

    This script is left out: it runs the tests, from the command's own folder, and is not
    under test even when `module` is this script.
    """
    parts = Path(module).parts
    found = []
    for loaded in list(sys.modules.values()):
        file = getattr(loaded, "__file__", None)
        path = Path(file).resolve() if file else None
        if path and path.parts[-len(parts) :] == parts and not path.is_relative_to(copy):
            found.append(str(path))
    return sorted(set(found) - {str(Path(__file__).resolve())})


def main(args: list[str]) -> int:
    if MODULE not in os.environ or IMPORT_ROOT not in os.environ:
        print(f"{MODULE} and {IMPORT_ROOT} must be set: {NOT_CAUGHT}")
        return 3
    copy = Path.cwd().resolve()
    sys.path.insert(0, str(copy / os.environ[IMPORT_ROOT]))
    status = verdict(pytest.main(args))
    outside = loaded_outside(os.environ[MODULE], copy)
    if outside:
        print(f"the tests loaded {os.environ[MODULE]} from outside poodle's copy: {outside}")
        return 3
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
