"""Integration tests that a run refuses to start when a reset cannot clear a list that
outlives a map: the waiting bodies or the waiting heals.

They are marked `integration`, so a plain pytest run and the hooks leave them out. See conftest.py
for the command that runs them. As in test_proximity_refusal_integration.py, each test builds a copy
of the plugin with one line changed, to stand in for a Mindustry version whose field has changed.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from .test_proximity_refusal_integration import assert_refused

pytestmark = pytest.mark.integration

RESET = Path("src/main/java/bulwark/mindustry/Reset.java")

FIELD = 'open(PhysicsProcess.class, "pendingAdds")'

MEND_FIELD = 'open(RegenProjector.class, "mendMap")'

BROKEN = {
    "the list's field is missing": (
        FIELD,
        'open(PhysicsProcess.class, "noSuchField")',
        "noSuchField",
    ),
    "the list's field has another type": (
        FIELD,
        'open(PhysicsProcess.class, "physics")',
        "PhysicsProcess.pendingAdds is not a Seq",
    ),
    "the waiting heals' field is missing": (
        MEND_FIELD,
        'open(RegenProjector.class, "noSuchField")',
        "noSuchField",
    ),
    "the waiting heals' field has another type": (
        MEND_FIELD,
        'open(RegenProjector.class, "taken")',
        "RegenProjector.mendMap is not an IntFloatMap",
    ),
}
"""For each fault: the source it replaces, what replaces it, and what the server's log then says."""


@pytest.mark.parametrize("fault", BROKEN)
def test_a_reset_is_refused_and_changes_nothing(fault: str, tmp_path: Path) -> None:
    assert_refused(
        tmp_path,
        RESET,
        BROKEN[fault],
        message="cannot reach every field a reset sets",
        logged="bulwark reset: cannot reach a field a reset sets",
    )
