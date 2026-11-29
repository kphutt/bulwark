"""Integration tests for place: real construction on a real Mindustry server.

They are marked `integration`, so a plain pytest run and the hooks leave them out. Each test starts
from a fresh copy of the launcher's map, Fork in survival, whose core starts with 200 copper and is
its only building. See conftest.py for the command that runs them.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Iterator

import pytest

from bulwark_mindustry import client, envelope, server
from bulwark_mindustry.client import BridgeClient, Building, Observation

from .conftest import RunningServer
from .test_bridge_integration import console, host_again, run_script, wait_for_no_game

pytestmark = pytest.mark.integration

DUO_COPPER = 35
"""A duo turret's cost in Mindustry v160.8: 35 copper and nothing else, from Blocks.duo."""

SLEEP_TICKS = 60
"""How long a building with nothing to do waits before it sleeps, in ticks: BuildingComp.timeToSleep
in Mindustry v160.8. A sleeping building leaves Groups.build, the game's group of buildings that
update, until it has something to do again."""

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


_js_runs = 0


def run_js(mindustry_server: RunningServer, script: str) -> None:
    """Run JavaScript in the server's console, and wait until it has run.

    Mindustry's console runs a script on the game thread and logs its value, so the script ends
    with a marker string and this waits for the marker in the log.
    """
    global _js_runs
    _js_runs += 1
    marker = f"bulwark-js-{_js_runs}"
    seen = len(mindustry_server.log)
    console(mindustry_server, f"js {script}; '{marker}'")
    deadline = time.monotonic() + 10
    while not any(marker in line for line in mindustry_server.log[seen:]):
        assert time.monotonic() < deadline, f"the console never ran: {script}"
        time.sleep(0.05)


def at(observation: Observation, x: int, y: int) -> Building | None:
    found = [b for b in observation.buildings if (b.x, b.y) == (x, y)]
    assert len(found) <= 1
    return found[0] if found else None


def builders(observation: Observation) -> list[str]:
    """The types of the observing team's units. On Fork's first waves, only the builder is one."""
    return [unit.type for unit in observation.units if unit.team == observation.team]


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
    seen = build_after_place(fresh, x, y, "duo", step_ticks=1, deadline_ticks=1200)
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
    bridge: BridgeClient,
    x: int,
    y: int,
    block: str,
    step_ticks: int = STEP_TICKS,
    deadline_ticks: int = BUILD_DEADLINE_TICKS,
) -> list[Observation]:
    """Step until the block at (x, y) is built, for a plan already placed."""
    seen: list[Observation] = []
    for _ in range(deadline_ticks // step_ticks):
        bridge.step(step_ticks)
        observation = bridge.observe()
        seen.append(observation)
        building = at(observation, x, y)
        if building is not None and building.block == block:
            return seen
    pytest.fail(f"{block} at ({x}, {y}) was not built within {deadline_ticks} ticks")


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


FORK_WALL = (115, 21, "salt-wall")
"""A tile of Fork that holds a static wall, which no block can be placed over."""


def test_a_placement_on_a_static_wall_is_refused(fresh: BridgeClient) -> None:
    x, y, wall = FORK_WALL
    placed = fresh.place("duo", x, y, 0)
    assert placed.reason == f"duo at ({x}, {y}) would overlap {wall} at ({x}, {y})."


@pytest.fixture
def global_rule(mindustry_server: RunningServer) -> Iterator[Callable[[str, str], None]]:
    """Set global rules for one test, applied from the next host on, and remove them after it.

    Ask for it after `fresh`, so it removes the rules before `fresh` hosts the map again.
    """
    names: list[str] = []

    def add(name: str, value: str) -> None:
        names.append(name)
        console(mindustry_server, f"rules add {name} {value}")

    try:
        yield add
    finally:
        for name in names:
            console(mindustry_server, f"rules remove {name}")


def test_the_cost_counts_the_maps_build_cost_multiplier(
    mindustry_server: RunningServer,
    fresh: BridgeClient,
    global_rule: Callable[[str, str], None],
) -> None:
    # At 6 times the cost, a duo costs 210 copper, more than the 200 the core holds.
    global_rule("buildCostMultiplier", "6")
    restart(mindustry_server, fresh)
    core = core_of(fresh.observe())
    placed = fresh.place("duo", core.x + 4, core.y, 0)
    assert placed.reason == "duo costs 210 copper, but the core has 200."
    # At 200/35 times the cost, a duo costs exactly the 200 copper the core holds, which is enough.
    global_rule("buildCostMultiplier", "5.7142857")
    restart(mindustry_server, fresh)
    seen = build(fresh, "duo", core.x + 4, core.y, 0)
    assert "copper" not in core_of(seen[-1]).items


def test_a_map_with_infinite_resources_skips_the_cost(
    mindustry_server: RunningServer,
    fresh: BridgeClient,
    global_rule: Callable[[str, str], None],
) -> None:
    global_rule("infiniteResources", "true")
    restart(mindustry_server, fresh)
    core = core_of(fresh.observe())
    build(fresh, "lancer", core.x + 4, core.y, 0)


def test_a_block_no_player_can_build_is_refused(fresh: BridgeClient) -> None:
    core = core_of(fresh.observe())
    # build1 is the construction site block itself, which is hidden from players.
    placed = fresh.place("build1", core.x + 4, core.y, 0)
    assert placed.reason == "build1 is not a block the team can build on this map."


def test_buildings_built_out_of_row_order_still_come_in_tile_order(fresh: BridgeClient) -> None:
    # The game keeps its lists of buildings in the order they were made. Build the higher row
    # first, so that order and tile order differ, and the reply must still come in tile order.
    core = core_of(fresh.observe())
    x = core.x + 4
    build(fresh, "duo", x, core.y + 3, 0)
    seen = build(fresh, "duo", x, core.y + 1, 0)
    # One builder built both: the plugin makes a new one only when the last has died.
    assert builders(seen[-1]) == ["beta"]
    result = fresh.call("observe")
    tiles = [(b["y"], b["x"]) for b in result["buildings"]]
    assert tiles == sorted(tiles)
    assert (core.y + 1, x) in tiles
    assert (core.y + 3, x) in tiles
    client.parse_observation(result)


def test_a_rotated_block_reports_its_rotation(fresh: BridgeClient) -> None:
    # A conveyor turns. Read each one as soon as it is built, and all of them again at the end,
    # once the first ones have sat empty long enough to sleep.
    core = core_of(fresh.observe())
    x = core.x + 4
    turns = ((1, core.y), (3, core.y + 1), (2, core.y + 2))
    for rotation, y in turns:
        seen = build(fresh, "conveyor", x, y, rotation)
        conveyor = at(seen[-1], x, y)
        assert conveyor is not None
        assert (conveyor.block, conveyor.rotation) == ("conveyor", rotation)
    fresh.step(SLEEP_TICKS * 2)
    later = fresh.observe()
    for rotation, y in turns:
        conveyor = at(later, x, y)
        assert conveyor is not None
        assert (conveyor.block, conveyor.rotation) == ("conveyor", rotation)


def updates(mindustry_server: RunningServer, x: int, y: int) -> bool:
    """Whether the building at (x, y) is in Groups.build, the game's group of buildings that update.

    It is the group observe once read its buildings from, so a test that finds a building missing
    from it shows that observe now finds the buildings the group leaves out.
    """
    script = (
        f"var b = Vars.world.build({x}, {y}); "
        "Groups.build.find(function(other){ return other == b }) != null"
    )
    value = run_script(mindustry_server, script)
    assert value in ("true", "false"), value
    return value == "true"


def test_a_built_wall_is_listed(mindustry_server: RunningServer, fresh: BridgeClient) -> None:
    # A wall's block never updates, so the game never puts a built wall in Groups.build.
    core = core_of(fresh.observe())
    x, y = core.x + 4, core.y
    build(fresh, "copper-wall", x, y, 0)
    fresh.step(SLEEP_TICKS * 2)
    observation = fresh.observe()
    wall = at(observation, x, y)
    assert wall is not None
    assert (wall.block, wall.team) == ("copper-wall", observation.team)
    assert wall.health > 0
    assert not updates(mindustry_server, x, y)
    # The check above can tell: the core, which updates, is in the group.
    assert updates(mindustry_server, core.x, core.y)


def test_a_large_wall_is_listed_once_at_its_own_tile(
    mindustry_server: RunningServer, fresh: BridgeClient
) -> None:
    # A 2 by 2 wall covers 4 tiles, and each of them points to the same building. It is listed
    # once, at the tile observe reports for an even size: just below and to the left of its center.
    core = core_of(fresh.observe())
    x, y = core.x + 4, core.y + 2
    observation = build(fresh, "copper-wall-large", x, y, 0)[-1]
    covered = [(x + dx, y + dy) for dx in (0, 1) for dy in (0, 1)]
    listed = [b for b in observation.buildings if (b.x, b.y) in covered]
    assert [(b.block, b.x, b.y) for b in listed] == [("copper-wall-large", x, y)]
    assert not updates(mindustry_server, x, y)


def test_a_conveyor_idle_past_the_sleep_time_is_still_listed(
    mindustry_server: RunningServer, fresh: BridgeClient
) -> None:
    # A conveyor with nothing on it sleeps once it has had nothing to do for SLEEP_TICKS, and a
    # sleeping building leaves Groups.build. Observe must list it all the same.
    core = core_of(fresh.observe())
    x, y = core.x + 4, core.y
    build(fresh, "conveyor", x, y, 1)
    fresh.step(SLEEP_TICKS * 5)
    observation = fresh.observe()
    conveyor = at(observation, x, y)
    assert conveyor is not None
    assert (conveyor.block, conveyor.rotation, conveyor.team) == ("conveyor", 1, observation.team)
    assert not updates(mindustry_server, x, y)
    # A sleeping building changes nothing, so observe gives the same reply again.
    assert fresh.call("observe") == fresh.call("observe")


def test_a_damaged_core_reports_its_health_now(
    mindustry_server: RunningServer, fresh: BridgeClient
) -> None:
    full = core_of(fresh.observe()).health
    # Mindustry's console runs JavaScript, and nothing else on Fork damages the core on demand.
    run_js(mindustry_server, "Vars.state.rules.defaultTeam.core().damage(500)")
    observation = fresh.observe()
    core = core_of(observation)
    assert 0 < core.health < full
    # The core's entry in buildings reads Building.health too, and the two must agree.
    entry = at(observation, core.x, core.y)
    assert entry is not None
    assert entry.health == core.health


def test_a_tile_far_from_the_core_is_built_too(fresh: BridgeClient) -> None:
    # The builder starts at the core, and its build range is 220 world units, 27.5 tiles. Fork's
    # tile (111, 72) is 40 tiles from its core at (145, 51), so it is built only if the builder
    # flies there.
    core = core_of(fresh.observe())
    assert (core.x, core.y) == (145, 51)
    build(fresh, "duo", 111, 72, 0)


def test_a_dead_builder_is_replaced(mindustry_server: RunningServer, fresh: BridgeClient) -> None:
    core = core_of(fresh.observe())
    build(fresh, "duo", core.x + 4, core.y, 0)
    run_js(mindustry_server, "Groups.unit.each(function(u){ u.kill() })")
    fresh.step(60)
    assert builders(fresh.observe()) == []
    seen = build(fresh, "duo", core.x + 4, core.y + 2, 0)
    assert builders(seen[-1]) == ["beta"]


def test_a_part_built_site_needs_only_what_is_left_to_pay(
    mindustry_server: RunningServer, fresh: BridgeClient
) -> None:
    core = core_of(fresh.observe())
    copper = core.items["copper"]
    x, y = core.x + 4, core.y
    assert fresh.place("duo", x, y, 0).accepted
    # Build until the site has paid at least 14 of the duo's 35 copper, then kill the builder.
    # Its plan dies with it, and the part-built site stays.
    for _ in range(1200):
        fresh.step(1)
        observation = fresh.observe()
        paid = copper - core_of(observation).items.get("copper", 0)
        if paid >= 14:
            break
    else:
        pytest.fail("the duo's site never paid 14 copper")
    site = at(observation, x, y)
    assert site is not None
    assert site.block == "build1"
    run_js(mindustry_server, "Groups.unit.each(function(u){ u.kill() })")
    left = DUO_COPPER - paid

    # With no copper, the reason names what the site still needs, not the whole price.
    set_copper = "Vars.state.rules.defaultTeam.core().items.set(Items.copper, {})"
    run_js(mindustry_server, set_copper.format(0))
    placed = fresh.place("duo", x, y, 0)
    assert placed.reason is not None
    match = re.fullmatch(
        r"duo still needs (\d+) copper to finish, but the core has 0\.", placed.reason
    )
    assert match is not None, placed.reason
    # The plugin reads the share paid from the site's progress, which is at most 1 item away
    # from what the core has given.
    assert abs(int(match.group(1)) - left) <= 1

    # With what is left plus 3, less than the whole price, the site is finished, and the core
    # pays exactly what was left.
    run_js(mindustry_server, set_copper.format(left + 3))
    assert left + 3 < DUO_COPPER
    seen = build(fresh, "duo", x, y, 0)
    assert core_of(seen[-1]).items.get("copper", 0) == 3


def test_the_builder_does_not_rebuild_a_destroyed_block_on_its_own(
    mindustry_server: RunningServer, fresh: BridgeClient
) -> None:
    # A destroyed block leaves a plan to rebuild it in the team's data, and the game's BuilderAI
    # builds those plans unless it only assists. The builder must build only what place asked for.
    core = core_of(fresh.observe())
    x, y = core.x + 4, core.y
    build(fresh, "duo", x, y, 0)
    run_js(mindustry_server, f"Vars.world.build({x}, {y}).kill()")
    for _ in range(20):
        fresh.step(60)
        assert at(fresh.observe(), x, y) is None


def test_a_unit_in_the_way_is_named(mindustry_server: RunningServer, fresh: BridgeClient) -> None:
    core = core_of(fresh.observe())
    x, y = core.x + 4, core.y
    # A dagger is a ground unit, and one of the team's own stands still with no command. The game
    # finds units through a tree it rebuilds each tick, so run one tick for the tree to hold it.
    run_js(mindustry_server, f"UnitTypes.dagger.spawn(Team.sharded, {x * 8}, {y * 8})")
    fresh.step(1)
    placed = fresh.place("duo", x, y, 0)
    assert placed.reason == f"A unit is in the way of duo at ({x}, {y})."


def test_a_team_with_no_core_cannot_place(
    mindustry_server: RunningServer, fresh: BridgeClient
) -> None:
    core = core_of(fresh.observe())
    run_js(mindustry_server, "Vars.state.rules.defaultTeam.core().kill()")
    placed = fresh.place("duo", core.x + 4, core.y, 0)
    assert placed.reason == "The team has no core, so no unit can build."


def test_the_same_block_facing_the_same_way_is_refused(fresh: BridgeClient) -> None:
    # A conveyor can replace a conveyor, to turn it, but not one facing the same way already.
    core = core_of(fresh.observe())
    x, y = core.x + 4, core.y
    build(fresh, "conveyor", x, y, 1)
    placed = fresh.place("conveyor", x, y, 1)
    assert placed.reason == f"The game's placement rules do not allow conveyor at ({x}, {y})."


def test_a_team_at_its_unit_cap_gets_no_builder(
    mindustry_server: RunningServer,
    fresh: BridgeClient,
    global_rule: Callable[[str, str], None],
) -> None:
    global_rule("unitCapVariable", "false")
    global_rule("unitCap", "0")
    restart(mindustry_server, fresh)
    core = core_of(fresh.observe())
    placed = fresh.place("duo", core.x + 4, core.y, 0)
    assert placed.reason == "The team is at its unit cap, so there is no unit to build with."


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
            {"block": "duo", "x": 9_999_999_999_999_999_999, "y": 1, "rotation": 0},
            "x must be at most 32767, got 9999999999999999999.",
        ),
        (
            {"block": "duo", "x": 1, "y": -9_999_999_999_999_999_999, "rotation": 0},
            "y must be at least 0, got -9999999999999999999.",
        ),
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
