"""Integration tests that a run refuses to start when neighbours cannot be given a fixed order.

They are marked `integration`, so a plain pytest run and the hooks leave them out. See conftest.py
for the command that runs them.

The plugin's `Proximity` class reaches four fields by reflection, two of Mindustry's and two of
Arc's, and a new version of either may drop or change one. The shipped plugin has no switch that
turns the fix off, so each test here builds a copy of the plugin's source with one line of
`Proximity.java` changed, to stand in for such a version. The copy lives in the test's own folder.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from bulwark_mindustry import envelope, server
from bulwark_mindustry.client import BridgeClient, RemoteError

from .conftest import build_plugin_locked, new_server_folder, start_server

pytestmark = pytest.mark.integration

PROXIMITY = Path("src/main/java/bulwark/mindustry/Proximity.java")

BROKEN = {
    "a set's field is missing": (
        'set(Tile.class, "tileSet")',
        'set(Tile.class, "noSuchField")',
        "noSuchField",
    ),
    "a set's field does not hold a plain ObjectSet": (
        'set(Building.class, "tmpTiles")',
        'set(Building.class, "sleepingEntities")',
        "Building.sleepingEntities is not a plain ObjectSet",
    ),
    "an iterator's field is missing": (
        '{"iterator1", "iterator2"}',
        '{"iterator1", "noSuchField"}',
        "noSuchField",
    ),
    "an iterator's field has another type": (
        '{"iterator1", "iterator2"}',
        '{"iterator1", "size"}',
        "Can not set int field arc.struct.ObjectSet.size",
    ),
    "the set does not use the new iterators": (
        "field.set(set, new ByPosition(set));",
        "",
        "ObjectSet.iterator does not use the new iterators",
    ),
}
"""For each fault: the source it replaces, what replaces it, and what the server's log then says."""


@pytest.mark.parametrize("fault", BROKEN)
def test_a_reset_is_refused_and_changes_nothing(fault: str, tmp_path: Path) -> None:
    assert_refused(
        tmp_path,
        PROXIMITY,
        BROKEN[fault],
        message="neighbours a fixed order",
        logged="bulwark proximity: cannot give neighbours a fixed order",
    )


def assert_refused(
    tmp_path: Path, java: Path, fault: tuple[str, str, str], message: str, logged: str
) -> None:
    """Build a copy of the plugin with one line of `java` changed, and check that every reset is
    refused with `message` and changes nothing, and that the log says `logged` and the reason."""
    old, new, reason = fault
    plugin = tmp_path / "plugin"
    shutil.copytree(server.PLUGIN_DIR, plugin, ignore=shutil.ignore_patterns("build", ".gradle"))
    source = (plugin / java).read_text(encoding="utf-8")
    assert source.count(old) == 1, f"{java.name} no longer has the line this test changes"
    (plugin / java).write_text(source.replace(old, new), encoding="utf-8")
    jar = build_plugin_locked(server.find_java(), plugin, tmp_path / "jar")

    with (
        start_server(jar, new_server_folder(tmp_path)) as running,
        BridgeClient.connect(running.port) as bridge,
    ):
        before = bridge.call("observe")
        for _ in range(2):
            with pytest.raises(RemoteError, match=message) as refused:
                bridge.reset("Maze", 0)
            assert refused.value.code == envelope.INTERNAL_ERROR
        after = bridge.call("observe")
        log = "\n".join(running.log)

    # The same map is still loaded, at the same tick. `episode` in it counts map loads.
    assert after == before
    assert logged in log
    assert reason in log
