"""Integration tests for remove and rotate: real deconstruction and rotation on a real server.

They are marked `integration`, so a plain pytest run and the hooks leave them out. Each test starts
from a fresh copy of the launcher's map, Fork in survival, whose core starts with 200 copper and is
its only building. See conftest.py for the command that runs them.
"""

from __future__ import annotations

from collections.abc import Callable

import pytest

from bulwark_mindustry import client, envelope
from bulwark_mindustry.client import BridgeClient, Observation

from .conftest import RunningServer
from .test_bridge_integration import console, host_again, wait_for_no_game
from .test_place_integration import (
    DUO_COPPER,
    at,
    build,
    core_of,
    fresh,  # noqa: F401  (a fixture, used by name)
    global_rule,  # noqa: F401  (a fixture, used by name)
    restart,
    run_js,
)

pytestmark = pytest.mark.integration

DECONSTRUCT_DEADLINE_TICKS = 3000


def step_until_gone(bridge: BridgeClient, x: int, y: int) -> list[Observation]:
    """Step one tick at a time until nothing stands at (x, y), and return every observation."""
    seen: list[Observation] = []
    for _ in range(DECONSTRUCT_DEADLINE_TICKS):
        bridge.step(1)
        seen.append(bridge.observe())
        if at(seen[-1], x, y) is None:
            return seen
    pytest.fail(
        f"the building at ({x}, {y}) was still there after {DECONSTRUCT_DEADLINE_TICKS} ticks"
    )


def test_a_turret_is_removed_over_game_time_and_refunded(fresh: BridgeClient) -> None:  # noqa: F811
    core = core_of(fresh.observe())
    x, y = core.x + 4, core.y
    built = build(fresh, "duo", x, y, 0)[-1]
    duo = at(built, x, y)
    assert duo is not None
    assert duo.block == "duo"
    copper = core_of(built).items["copper"]
    assert copper == core.items["copper"] - DUO_COPPER

    removed = fresh.remove(x, y)
    assert removed == client.RemoveResult(accepted=True, reason=None)
    # remove runs no ticks and changes nothing by itself.
    unchanged = fresh.observe()
    assert unchanged.tick == built.tick
    assert at(unchanged, x, y) == duo
    assert core_of(unchanged).items == core_of(built).items

    seen = step_until_gone(fresh, x, y)
    # It took game time: a construction site stood where the duo was, over many ticks.
    sites = [o for o in seen if (b := at(o, x, y)) is not None and b.block == "build1"]
    assert len(sites) > 10, len(sites)
    # The core was refunded as the site came down, part of the cost and never all of it.
    refunded = core_of(seen[-1]).items["copper"] - copper
    assert 0 < refunded < DUO_COPPER, refunded
    paid = [core_of(o).items["copper"] for o in sites]
    assert any(copper < amount < copper + refunded for amount in paid), paid


def test_a_conveyor_is_rotated_at_once(fresh: BridgeClient) -> None:  # noqa: F811
    core = core_of(fresh.observe())
    x, y = core.x + 4, core.y
    seen = build(fresh, "conveyor", x, y, 0)
    conveyor = at(seen[-1], x, y)
    assert conveyor is not None
    assert conveyor.rotation == 0
    # One turn, three, two, one back and none. Rotate runs no ticks, so each is read right after
    # the call, at the same tick.
    for rotation in (1, 3, 2, 0, 0):
        tick = fresh.observe().tick
        assert fresh.rotate(x, y, rotation) == client.RotateResult(accepted=True, reason=None)
        after = fresh.observe()
        assert after.tick == tick
        conveyor = at(after, x, y)
        assert conveyor is not None
        assert (conveyor.block, conveyor.rotation) == ("conveyor", rotation)


def test_removing_from_an_empty_tile_is_refused_with_a_reason(fresh: BridgeClient) -> None:  # noqa: F811
    core = core_of(fresh.observe())
    x, y = core.x + 4, core.y
    result = fresh.remove(x, y)
    assert result == client.RemoveResult(
        accepted=False, reason=f"There is no building at ({x}, {y}) to remove."
    )
    # Nothing was queued, so no builder was made.
    after = fresh.observe()
    assert [u for u in after.units if u.team == after.team] == []


def test_removing_past_the_edge_of_the_map_is_refused(fresh: BridgeClient) -> None:  # noqa: F811
    assert fresh.remove(32767, 32767).reason == "(32767, 32767) is past the edge of the map."


def test_the_core_cannot_be_removed(fresh: BridgeClient) -> None:  # noqa: F811
    core = core_of(fresh.observe())
    result = fresh.remove(core.x, core.y)
    assert result.reason == (
        f"{core.block} at ({core.x}, {core.y}) is the team's core, "
        "and the game does not let a team remove it."
    )
    # A tile the core only covers names the core too.
    assert fresh.remove(core.x + 1, core.y).reason == result.reason


def test_a_building_of_another_team_is_left_alone(
    mindustry_server: RunningServer,
    fresh: BridgeClient,  # noqa: F811
) -> None:
    core = core_of(fresh.observe())
    x, y = core.x + 4, core.y
    run_js(mindustry_server, f"Vars.world.tile({x}, {y}).setNet(Blocks.duo, Team.crux, 0)")
    assert (
        fresh.remove(x, y).reason
        == f"duo at ({x}, {y}) belongs to crux, so sharded cannot remove it."
    )
    assert (
        fresh.rotate(x, y, 1).reason
        == f"duo at ({x}, {y}) belongs to crux, so sharded cannot rotate it."
    )


def test_a_team_with_no_core_cannot_remove(
    mindustry_server: RunningServer,
    fresh: BridgeClient,  # noqa: F811
) -> None:
    core = core_of(fresh.observe())
    run_js(mindustry_server, "Vars.state.rules.defaultTeam.core().kill()")
    assert fresh.remove(core.x + 4, core.y).reason == "The team has no core, so no unit can build."


def test_rotating_an_empty_tile_is_refused(fresh: BridgeClient) -> None:  # noqa: F811
    core = core_of(fresh.observe())
    x, y = core.x + 4, core.y
    assert fresh.rotate(x, y, 1).reason == f"There is no building at ({x}, {y}) to rotate."
    assert fresh.rotate(32767, 0, 1).reason == "(32767, 0) is past the edge of the map."


def test_a_block_that_cannot_turn_is_not_rotated(fresh: BridgeClient) -> None:  # noqa: F811
    core = core_of(fresh.observe())
    x, y = core.x + 4, core.y
    build(fresh, "duo", x, y, 0)
    assert fresh.rotate(x, y, 2).reason == f"duo at ({x}, {y}) cannot be rotated."
    assert fresh.rotate(core.x, core.y, 2).reason == (
        f"{core.block} at ({core.x}, {core.y}) cannot be rotated."
    )


@pytest.mark.parametrize(
    ("method", "params", "message"),
    [
        ("remove", None, "remove needs x, y and episode params."),
        ("remove", {"x": 1, "y": 2}, "remove needs an episode param."),
        ("remove", {"x": 1, "y": 2, "episode": -1}, "episode must be at least 0, got -1."),
        ("rotate", {"x": 1, "y": 2, "rotation": 0}, "rotate needs an episode param."),
        ("rotate", {"x": 1, "y": 2, "rotation": 0, "episode": "1"}, "episode must be an integer."),
        ("remove", {"x": 1, "episode": 0}, "remove needs a y param."),
        (
            "remove",
            {"x": 1, "y": 2, "rotation": 0, "episode": 0},
            'remove has an unknown param "rotation".',
        ),
        ("remove", {"x": -1, "y": 2, "episode": 0}, "x must be at least 0, got -1."),
        ("remove", {"x": 1.5, "y": 2, "episode": 0}, "x must be an integer."),
        ("remove", {"x": 1, "y": 32768, "episode": 0}, "y must be at most 32767, got 32768."),
        ("rotate", {}, "rotate needs x, y, rotation and episode params."),
        ("rotate", {"x": 1, "y": 2, "episode": 0}, "rotate needs a rotation param."),
        (
            "rotate",
            {"x": 1, "y": 2, "rotation": 4, "episode": 0},
            "rotation must be at most 3, got 4.",
        ),
        (
            "rotate",
            {"x": 1, "y": 2, "rotation": -1, "episode": 0},
            "rotation must be at least 0, got -1.",
        ),
        ("rotate", {"x": 1, "y": 2, "rotation": "1", "episode": 0}, "rotation must be an integer."),
        (
            "rotate",
            {"x": 1, "y": 2, "rotation": 1, "block": "duo", "episode": 0},
            'rotate has an unknown param "block".',
        ),
    ],
)
def test_bad_params_are_refused_with_a_reason(
    bridge: BridgeClient, method: str, params: dict[str, object] | None, message: str
) -> None:
    with pytest.raises(client.RemoteError) as caught:
        bridge.call(method, params)
    assert caught.value.code == envelope.INVALID_PARAMS
    assert message in str(caught.value)


@pytest.mark.parametrize(
    ("method", "text"), [("remove", "nothing to remove"), ("rotate", "nothing to rotate")]
)
def test_remove_and_rotate_with_no_map_are_refused(
    mindustry_server: RunningServer, bridge: BridgeClient, method: str, text: str
) -> None:
    console(mindustry_server, "stop")
    wait_for_no_game(bridge)
    try:
        with pytest.raises(client.RemoteError) as caught:
            if method == "remove":
                bridge.remove(1, 1, 0)
            else:
                bridge.rotate(1, 1, 0, 0)
        assert caught.value.code == client.NO_GAME
        assert text in str(caught.value)
    finally:
        host_again(mindustry_server, bridge)


def test_a_big_block_is_removed_from_a_tile_it_only_covers(
    mindustry_server: RunningServer,
    fresh: BridgeClient,  # noqa: F811
) -> None:
    core = core_of(fresh.observe())
    x, y = core.x + 4, core.y
    # A scatter is 2 by 2: observe reports (x, y), and it covers up to (x + 1, y + 1). The map
    # has no ore for a cheaper 2 by 2 block that updates, so the test sets one in place.
    run_js(mindustry_server, f"Vars.world.tile({x}, {y}).setNet(Blocks.scatter, Team.sharded, 0)")
    fresh.step(1)
    scatter = at(fresh.observe(), x, y)
    assert scatter is not None
    assert scatter.block == "scatter"
    assert fresh.remove(x + 1, y + 1).accepted
    step_until_gone(fresh, x, y)


def test_a_team_at_its_unit_cap_cannot_remove(
    mindustry_server: RunningServer,
    fresh: BridgeClient,  # noqa: F811
    global_rule: Callable[[str, str], None],  # noqa: F811
) -> None:
    global_rule("unitCapVariable", "false")
    global_rule("unitCap", "0")
    restart(mindustry_server, fresh)
    core = core_of(fresh.observe())
    x, y = core.x + 4, core.y
    run_js(mindustry_server, f"Vars.world.tile({x}, {y}).setNet(Blocks.duo, Team.sharded, 0)")
    assert (
        fresh.remove(x, y).reason
        == "The team is at its unit cap, so there is no unit to build with."
    )
