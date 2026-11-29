"""Integration tests for place: real construction on a real Mindustry server.

They are marked `integration`, so a plain pytest run and the hooks leave them out. Each test starts
from a fresh copy of the launcher's map, Fork in survival, whose core starts with 200 copper and is
its only building. See conftest.py for the command that runs them.
"""

from __future__ import annotations

import time
from collections.abc import Iterator

import pytest

from bulwark_mindustry import client, envelope, server
from bulwark_mindustry.client import BridgeClient, Building, Observation

from .conftest import RunningServer
from .test_bridge_integration import console, host_again, wait_for_no_game

pytestmark = pytest.mark.integration

DUO_COPPER = 35
"""A duo turret's cost in Mindustry v160.8: 35 copper and nothing else, from Blocks.duo."""

STEP_TICKS = 30
BUILD_DEADLINE_TICKS = 6000
"""Far more than the builder needs to reach a tile by the core and build a small block there."""


@pytest.fixture
def fresh(mindustry_server: RunningServer) -> Iterator[BridgeClient]:
    """A connection to a freshly hosted copy of the launcher's map, hosted again afterwards."""
    with BridgeClient.connect(mindustry_server.port, timeout=60) as bridge:
        restart(mindustry_server, bridge)
        try:
            yield bridge
        finally:
            restart(mindustry_server, bridge)


def restart(mindustry_server: RunningServer, bridge: BridgeClient) -> None:
    """Stop the map, host the launcher's map again, and wait until a step runs on it."""
    # The session's server may still be loading its first map, so wait for it to run first.
    wait_for_a_step(bridge)
    console(mindustry_server, "stop")
    wait_for_no_game(bridge)
    console(mindustry_server, f"host {server.DEFAULT_MAP} {server.DEFAULT_MODE}")
    wait_for_a_step(bridge)


def wait_for_a_step(bridge: BridgeClient) -> None:
    """Step 1 tick, again and again, until a map is loaded and the step runs on it."""
    deadline = time.monotonic() + 60
    while True:
        try:
            bridge.step(1)
            return
        except client.RemoteError as error:
            # While a map loads, a step can find no map, or see the map reset under it.
            assert error.code in (client.NO_GAME, client.MAP_ENDED), error
        assert time.monotonic() < deadline, "the server never loaded the map"
        time.sleep(0.1)


def at(observation: Observation, x: int, y: int) -> Building | None:
    found = [b for b in observation.buildings if (b.x, b.y) == (x, y)]
    assert len(found) <= 1
    return found[0] if found else None


def core_of(observation: Observation) -> client.Core:
    assert observation.core is not None
    return observation.core


def build(bridge: BridgeClient, block: str, x: int, y: int, rotation: int) -> list[Observation]:
    """Place a block, then step until it stands built, and return every observation on the way."""
    placed = bridge.place(block, x, y, rotation)
    assert placed.accepted, placed.reason
    return build_after_place(bridge, x, y, block)


def test_a_turret_by_the_core_is_built_over_game_time_and_paid_for(fresh: BridgeClient) -> None:
    before = fresh.observe()
    core = core_of(before)
    copper = core.items["copper"]
    # Fork's core is a 4 by 4 core-foundation, which covers x - 1 to x + 2, so x + 4 leaves a gap.
    x, y = core.x + 4, core.y
    assert at(before, x, y) is None

    placed = fresh.place("duo", x, y, 0)
    assert placed == client.PlaceResult(accepted=True, reason=None)
    # place runs no ticks and builds nothing by itself.
    unchanged = fresh.observe()
    assert unchanged.tick == before.tick
    assert at(unchanged, x, y) is None
    assert core_of(unchanged).items == core.items

    # Step one tick at a time, so the observations catch every stage of a build that is short.
    seen = build_after_place(fresh, x, y, "duo", step_ticks=1)
    # While it is built, the tile holds Mindustry's construction block for a 1 by 1 block.
    sites = [o for o in seen if (b := at(o, x, y)) is not None and b.block == "build1"]
    assert sites, "the duo was never seen under construction"
    assert all(at(o, x, y).team == before.team for o in sites)  # type: ignore[union-attr]
    # The core pays as the build goes, so some site was seen part paid for.
    paid = [core_of(o).items.get("copper", 0) for o in sites]
    assert any(copper - DUO_COPPER < amount < copper for amount in paid), paid
    # It took game time: the site stood through many ticks before the duo was done.
    assert len(sites) > 10, len(sites)
    done = seen[-1]
    duo = at(done, x, y)
    assert duo is not None
    assert duo.team == before.team
    assert duo.health > 0
    assert core_of(done).items.get("copper", 0) == copper - DUO_COPPER


def build_after_place(
    bridge: BridgeClient, x: int, y: int, block: str, step_ticks: int = STEP_TICKS
) -> list[Observation]:
    """Step until the block at (x, y) is built, for a plan already placed."""
    seen: list[Observation] = []
    for _ in range(BUILD_DEADLINE_TICKS // step_ticks):
        bridge.step(step_ticks)
        observation = bridge.observe()
        seen.append(observation)
        building = at(observation, x, y)
        if building is not None and building.block == block:
            return seen
    pytest.fail(f"{block} at ({x}, {y}) was not built within {BUILD_DEADLINE_TICKS} ticks")


def test_a_placement_the_core_cannot_afford_is_refused_with_a_reason(fresh: BridgeClient) -> None:
    before = fresh.observe()
    core = core_of(before)
    x, y = core.x + 4, core.y
    # A lancer costs 60 copper, 70 lead, 60 silicon and 30 titanium in Mindustry v160.8, from
    # Blocks.lancer, and Fork's core starts with copper only. The reason names the first item short.
    placed = fresh.place("lancer", x, y, 0)
    assert not placed.accepted
    assert placed.reason == "lancer costs 70 lead, but the core has 0."
    # Nothing was queued: stepping builds nothing and spends nothing.
    fresh.step(600)
    after = fresh.observe()
    assert after.buildings == before.buildings
    assert core_of(after).items == core.items


def test_a_placement_on_a_taken_tile_is_refused_with_a_reason(fresh: BridgeClient) -> None:
    before = fresh.observe()
    core = core_of(before)
    placed = fresh.place("duo", core.x, core.y, 0)
    assert not placed.accepted
    assert placed.reason == (
        f"duo at ({core.x}, {core.y}) would overlap {core.block} at ({core.x}, {core.y})."
    )
    # A tile the core covers that is not its own reported tile names the core's tile.
    placed = fresh.place("duo", core.x - 1, core.y + 2, 0)
    assert placed.reason == (
        f"duo at ({core.x - 1}, {core.y + 2}) would overlap {core.block} at ({core.x}, {core.y})."
    )


def test_a_placement_on_a_tile_already_built_on_is_refused(fresh: BridgeClient) -> None:
    core = core_of(fresh.observe())
    x, y = core.x + 4, core.y
    build(fresh, "duo", x, y, 0)
    placed = fresh.place("conveyor", x, y, 0)
    assert placed.reason == f"conveyor at ({x}, {y}) would overlap duo at ({x}, {y})."


def test_a_placement_past_the_edge_of_the_map_is_refused(fresh: BridgeClient) -> None:
    placed = fresh.place("duo", client.MAX_COORDINATE, 0, 0)
    assert (
        placed.reason
        == f"duo at ({client.MAX_COORDINATE}, 0) would reach past the edge of the map."
    )


def test_a_block_no_player_can_build_is_refused(fresh: BridgeClient) -> None:
    core = core_of(fresh.observe())
    # build1 is the construction site block itself, which is hidden from players.
    placed = fresh.place("build1", core.x + 4, core.y, 0)
    assert placed.reason == "build1 is not a block the team can build on this map."


def test_buildings_built_out_of_row_order_still_come_in_tile_order(fresh: BridgeClient) -> None:
    # The game keeps buildings in the order they were made. Build the higher row first, so that
    # order and tile order differ, and the reply must still come in tile order. Duos, because a
    # turret stays in Groups.build, where an idle conveyor or a wall would not.
    core = core_of(fresh.observe())
    x = core.x + 4
    build(fresh, "duo", x, core.y + 3, 0)
    build(fresh, "duo", x, core.y + 1, 0)
    result = fresh.call("observe")
    tiles = [(b["y"], b["x"]) for b in result["buildings"]]
    assert tiles == sorted(tiles)
    assert (core.y + 1, x) in tiles
    assert (core.y + 3, x) in tiles
    client.parse_observation(result)


def test_a_rotated_block_reports_its_rotation(fresh: BridgeClient) -> None:
    # A conveyor turns. An empty one sleeps 60 ticks after it is built, and a sleeping building
    # leaves Groups.build, so read each one in the first observation after it is built, which
    # comes at most one step of 30 ticks later.
    core = core_of(fresh.observe())
    x = core.x + 4
    for rotation, y in ((1, core.y), (3, core.y + 1), (2, core.y + 2)):
        seen = build(fresh, "conveyor", x, y, rotation)
        conveyor = at(seen[-1], x, y)
        assert conveyor is not None
        assert (conveyor.block, conveyor.rotation) == ("conveyor", rotation)


def test_a_damaged_core_reports_its_health_now(
    mindustry_server: RunningServer, fresh: BridgeClient
) -> None:
    before = fresh.observe()
    full = core_of(before).health
    # Mindustry's console runs JavaScript, and nothing else on Fork damages the core on demand.
    console(mindustry_server, "js Vars.state.rules.defaultTeam.core().damage(500)")
    deadline = time.monotonic() + 10
    while True:
        observation = fresh.observe()
        core = core_of(observation)
        if core.health < full:
            break
        assert time.monotonic() < deadline, "the console never damaged the core"
        time.sleep(0.1)
    assert 0 < core.health < full
    # The core's entry in buildings reads Building.health too, and the two must agree.
    entry = at(observation, core.x, core.y)
    assert entry is not None
    assert entry.health == core.health


@pytest.mark.parametrize(
    ("params", "message"),
    [
        (None, "place needs block, x, y and rotation params."),
        ({}, "place needs block, x, y and rotation params."),
        ({"block": "duo", "x": 1, "y": 1}, "place needs a rotation param."),
        ({"x": 1, "y": 1, "rotation": 0}, "place needs a block param."),
        ({"block": "duo", "x": 1, "y": 1, "rotation": 0, "team": "crux"}, 'unknown param "team"'),
        ({"block": 7, "x": 1, "y": 1, "rotation": 0}, "block must be a string."),
        ({"block": "dou", "x": 1, "y": 1, "rotation": 0}, 'There is no block named "dou".'),
        ({"block": "duo", "x": 1.5, "y": 1, "rotation": 0}, "x must be an integer."),
        ({"block": "duo", "x": 1, "y": "1", "rotation": 0}, "y must be an integer."),
        ({"block": "duo", "x": -1, "y": 1, "rotation": 0}, "x must be at least 0, got -1."),
        (
            {"block": "duo", "x": 1, "y": 32768, "rotation": 0},
            "y must be at most 32767, got 32768.",
        ),
        ({"block": "duo", "x": 1, "y": 1, "rotation": 4}, "rotation must be at most 3, got 4."),
        ({"block": "duo", "x": 1, "y": 1, "rotation": -1}, "rotation must be at least 0, got -1."),
        (
            {"block": "duo", "x": 10**30, "y": 1, "rotation": 0},
            f"x must be at most 32767, got {10**30}.",
        ),
    ],
)
def test_place_refuses_bad_params_with_a_reason(
    bridge: BridgeClient, params: dict[str, object] | None, message: str
) -> None:
    with pytest.raises(client.RemoteError) as caught:
        bridge.call("place", params)
    assert caught.value.code == envelope.INVALID_PARAMS
    assert message in str(caught.value)


def test_place_with_no_map_is_refused(
    mindustry_server: RunningServer, bridge: BridgeClient
) -> None:
    console(mindustry_server, "stop")
    wait_for_no_game(bridge)
    try:
        with pytest.raises(client.RemoteError) as caught:
            bridge.place("duo", 1, 1, 0)
        assert caught.value.code == client.NO_GAME
        assert "nowhere to place a block" in str(caught.value)
    finally:
        host_again(mindustry_server, bridge)
