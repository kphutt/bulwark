"""Integration tests for the ground pathfinder on game time, on a real server.

They are marked `integration`, so a plain pytest run and the hooks leave them out. See conftest.py
for the command that runs them.

Mindustry's `Pathfinder` builds its flow fields on a thread of its own, on wall-clock time. The
plugin stops that thread at each map load, and builds every field on the game thread at the end of
each tick, in full. It rebuilds every field after a tile changes, at most once every 6 ticks. These
tests read the pathfinder through the server's console, between steps, while the game is paused.
Each test starts with a reset and ends with one, which leaves the launcher's map loaded.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from bulwark_mindustry import server
from bulwark_mindustry.adapter import STEP_READ_TIMEOUT_SECONDS
from bulwark_mindustry.client import BridgeClient

from .conftest import RunningServer
from .test_bridge_integration import run_script

pytestmark = pytest.mark.integration

MAP = server.DEFAULT_MAP

REFRESH_TICKS = 6
"""The fewest ticks between two rebuilds after tile changes. Pathing.REFRESH_TICKS must match."""

GROUND, LEGS = 0, 1
"""`Pathfinder.costGround` and `Pathfinder.costLegs`, two of the game's path cost types."""

PATHFINDER_THREADS = (
    "var n = 0; var ts = java.lang.Thread.getAllStackTraces().keySet().toArray();"
    ' for (var i = 0; i < ts.length; i++) { if (ts[i].getName() == "Pathfinder") n++ }; n'
)
"""A script that counts the live threads named "Pathfinder", the name Pathfinder.start gives its
thread."""

WALL_TILES = ((140, 44), (148, 46), (142, 56))
"""Three open floor tiles near Fork's core, at 145, 51, where a wall changes the wave team's path
costs."""

NEW_CORE = (130, 60)
"""The centre of an open 3 by 3 patch of floor on Fork, where a second core of the agent's team can
stand."""

LARGE_MAP = "Archipelago"
"""The largest built-in map, 500 by 500 tiles. One of its flow fields takes the game's thread more
than the 8 ms that Pathfinder gives one field in one pass."""


def field(cost: int) -> str:
    """The wave team's flow field to the core, for one cost type. Asking for it makes it."""
    return (
        f"Vars.pathfinder.getField(Team.crux, {cost}, Packages.mindustry.ai.Pathfinder.fieldCore)"
    )


def complete(mindustry_server: RunningServer, cost: int) -> bool:
    return run_script(mindustry_server, f"{field(cost)}.hasCompleteWeights()") == "true"


def weight_sum(mindustry_server: RunningServer, cost: int) -> int:
    """The sum of a field's last complete weights. A rebuild after a tile change alters it."""
    script = (
        f"var w = {field(cost)}.completeWeights; var s = 0;"
        " for (var i = 0; i < w.length; i++) { s += w[i] }; s"
    )
    return int(float(run_script(mindustry_server, script)))


def build(mindustry_server: RunningServer, block: str, x: int, y: int) -> None:
    """Put a block of the agent's team on a tile at once, which fires a tile change."""
    run_script(
        mindustry_server,
        f"Vars.world.tile({x}, {y}).setNet(Blocks.{block}, Vars.state.rules.defaultTeam, 0); 1",
    )


def build_wall(mindustry_server: RunningServer, x: int, y: int) -> None:
    build(mindustry_server, "copperWall", x, y)


def weight_at(mindustry_server: RunningServer, cost: int, x: int, y: int) -> int:
    """A field's last complete weight at a tile. A target of the field has weight 0."""
    script = f"{field(cost)}.completeWeights[Vars.world.tile({x}, {y}).array()]"
    return int(float(run_script(mindustry_server, script)))


@pytest.fixture
def fresh(mindustry_server: RunningServer) -> Iterator[BridgeClient]:
    """A connection on a fresh reset of the launcher's map, reset again after the test."""
    with BridgeClient.connect(mindustry_server.port, timeout=STEP_READ_TIMEOUT_SECONDS) as bridge:
        bridge.reset(MAP, 0)
        try:
            yield bridge
        finally:
            bridge.reset(MAP, 0)


def test_the_pathfinder_has_no_thread_of_its_own_after_a_reset(
    fresh: BridgeClient, mindustry_server: RunningServer
) -> None:
    fresh.step(30)
    assert run_script(mindustry_server, PATHFINDER_THREADS) == "0"


def test_a_field_asked_for_between_ticks_is_complete_after_one_tick(
    fresh: BridgeClient, mindustry_server: RunningServer
) -> None:
    # No unit walks on legs on Fork, so nothing has asked for this field before.
    assert not complete(mindustry_server, LEGS)
    fresh.step(1)
    assert complete(mindustry_server, LEGS)


def test_a_tile_change_rebuilds_the_fields_at_most_once_every_6_ticks(
    fresh: BridgeClient, mindustry_server: RunningServer
) -> None:
    complete(mindustry_server, GROUND)
    fresh.step(1)
    assert complete(mindustry_server, GROUND)
    before = weight_sum(mindustry_server, GROUND)

    # No rebuild has run since the reset, so the first tile change is rebuilt in the next tick.
    build_wall(mindustry_server, *WALL_TILES[0])
    fresh.step(1)
    first = weight_sum(mindustry_server, GROUND)
    assert first != before

    # The next change waits until 6 ticks have passed since that rebuild.
    build_wall(mindustry_server, *WALL_TILES[1])
    fresh.step(REFRESH_TICKS - 1)
    assert weight_sum(mindustry_server, GROUND) == first
    fresh.step(1)
    second = weight_sum(mindustry_server, GROUND)
    assert second != first

    # With no change in between, the next one is rebuilt in the next tick, however long it waits.
    fresh.step(REFRESH_TICKS + 2)
    build_wall(mindustry_server, *WALL_TILES[2])
    fresh.step(1)
    assert weight_sum(mindustry_server, GROUND) != second


def test_a_reset_lets_the_next_tile_change_rebuild_at_once(
    fresh: BridgeClient, mindustry_server: RunningServer
) -> None:
    # A rebuild just before the reset, so the old map's count of ticks is still below 6.
    complete(mindustry_server, GROUND)
    fresh.step(1)
    build_wall(mindustry_server, *WALL_TILES[0])
    fresh.step(1)

    fresh.reset(MAP, 0)
    complete(mindustry_server, GROUND)
    fresh.step(1)
    before = weight_sum(mindustry_server, GROUND)
    build_wall(mindustry_server, *WALL_TILES[1])
    fresh.step(1)
    assert weight_sum(mindustry_server, GROUND) != before


def test_a_rebuild_finds_the_fields_targets_again(
    fresh: BridgeClient, mindustry_server: RunningServer
) -> None:
    # The wave team's ground field leads to the agent's cores, so a new core is a new target.
    complete(mindustry_server, GROUND)
    fresh.step(1)
    assert weight_at(mindustry_server, GROUND, *NEW_CORE) > 0
    build(mindustry_server, "coreShard", *NEW_CORE)
    fresh.step(1)
    assert weight_at(mindustry_server, GROUND, *NEW_CORE) == 0


def test_a_field_on_the_largest_map_is_complete_after_one_tick(
    fresh: BridgeClient, mindustry_server: RunningServer
) -> None:
    fresh.reset(LARGE_MAP, 0)
    assert not complete(mindustry_server, LEGS)
    fresh.step(1)
    assert complete(mindustry_server, LEGS)


def test_a_field_set_up_in_the_tick_of_a_refresh_matches_one_set_up_a_tick_later(
    fresh: BridgeClient, mindustry_server: RunningServer
) -> None:
    # A wall makes the next tick refresh, and the legs field is asked for before that same tick,
    # so the refresh marks it dirty while the frontier its set-up filled is still full. The game's
    # own pass builds it first and retargets it only once that frontier is empty.
    build_wall(mindustry_server, *WALL_TILES[0])
    complete(mindustry_server, LEGS)
    fresh.step(1)
    same_tick = weight_sum(mindustry_server, LEGS)

    fresh.reset(MAP, 0)
    build_wall(mindustry_server, *WALL_TILES[0])
    fresh.step(1)
    complete(mindustry_server, LEGS)
    fresh.step(1)
    assert weight_sum(mindustry_server, LEGS) == same_tick
