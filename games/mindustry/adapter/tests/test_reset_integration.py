"""Integration tests for reset: the adapter's client against the real plugin on a real server.

They are marked `integration`, so a plain pytest run and the hooks leave them out. See conftest.py
for the command that runs them. Each test leaves the server on the launcher's map, as the tests in
test_bridge_integration.py expect.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

import pytest

from bulwark_mindustry import benchmark, client, envelope, maps, server
from bulwark_mindustry.adapter import STEP_READ_TIMEOUT_SECONDS
from bulwark_mindustry.client import BridgeClient

from .conftest import RunningServer
from .test_bridge_integration import console, run_script, wait_for_no_game

pytestmark = pytest.mark.integration

MAP = server.DEFAULT_MAP


@pytest.fixture
def slow_bridge(mindustry_server: RunningServer) -> Iterator[BridgeClient]:
    """A connection with a read timeout long enough to step to the first wave, which leaves the
    launcher's map when the test ends."""
    with BridgeClient.connect(
        mindustry_server.port, timeout=STEP_READ_TIMEOUT_SECONDS
    ) as connection:
        try:
            yield connection
        finally:
            connection.reset(MAP, 0)


def raw_reset(bridge: BridgeClient, params: dict[str, Any]) -> Any:
    return bridge.call("reset", params)


def body(value: Any) -> str:
    """The text of a JSON value as the plugin writes it: members in order, no spaces."""
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


def assert_only_the_episode_moved_on(first: Any, second: Any) -> None:
    """Check that two reset results are the same text once `episode`, which counts map loads and so
    goes up by one, is set back."""
    episode = first["observation"]["episode"]
    assert second["observation"]["episode"] == episode + 1
    same_episode = {**second, "observation": {**second["observation"], "episode": episode}}
    assert body(first) == body(same_episode)


def test_the_same_map_and_seed_twice_give_tick_zero_and_the_same_first_observation(
    slow_bridge: BridgeClient,
) -> None:
    first = raw_reset(slow_bridge, {"map": MAP, "seed": 42})
    slow_bridge.step(500, episode=first["observation"]["episode"])
    second = raw_reset(slow_bridge, {"map": MAP, "seed": 42})
    assert first["observation"]["tick"] == 0
    assert_only_the_episode_moved_on(first, second)
    parsed = client.parse_reset_result(second)
    assert parsed.map == MAP
    assert parsed.seed == 42
    assert parsed.settings == {"mode": client.DEFAULT_MODE}
    assert parsed.observation.core is not None


def test_a_reset_leaves_the_game_paused_at_tick_zero(
    mindustry_server: RunningServer, bridge: BridgeClient
) -> None:
    bridge.step(300, episode=bridge.observe().episode)
    result = bridge.reset(MAP, 1)
    # A console script runs as a posted task, at the start of the next frame, before the clock's
    # own update. It already sees the game paused.
    assert run_script(mindustry_server, "Vars.state.isPaused()") == "true"
    # No tick runs between the reset and the next request: observe still sees tick 0, and a
    # step of 1 tick ends at tick 1.
    assert bridge.observe() == result.observation
    assert bridge.step(1).tick == 1
    assert bridge.step(120).tick == 121


def test_an_unknown_map_is_refused_with_a_reason_and_changes_nothing(bridge: BridgeClient) -> None:
    bridge.reset(MAP, 3)
    bridge.step(10)
    before = bridge.observe()
    with pytest.raises(client.RemoteError) as caught:
        bridge.reset("No Such Map", 3)
    assert caught.value.code == envelope.INVALID_PARAMS
    message = str(caught.value)
    assert 'The server has no map named "No Such Map".' in message
    assert MAP in message, "the reason lists the built-in maps"
    assert bridge.observe() == before


def test_a_map_name_must_match_exactly(bridge: BridgeClient) -> None:
    for name in (MAP.lower(), MAP.upper(), f" {MAP}", f"{MAP}_"):
        with pytest.raises(client.RemoteError, match="no map named") as caught:
            bridge.reset(name, 0)
        assert caught.value.code == envelope.INVALID_PARAMS


def test_a_built_in_map_whose_name_has_a_space_loads(bridge: BridgeClient) -> None:
    try:
        assert bridge.reset("Mud Flats", 0).map == "Mud Flats"
    finally:
        bridge.reset(MAP, 0)


@pytest.mark.parametrize(
    ("params", "message"),
    [
        (None, "reset needs a map param and a seed param."),
        ({"seed": 1}, "reset needs a map param."),
        ({"map": MAP}, "reset needs a seed param."),
        ({"map": "", "seed": 1}, "map must be a map's name, as a non-empty string."),
        ({"map": 1, "seed": 1}, "map must be a map's name, as a non-empty string."),
        ({"map": MAP, "seed": -1}, "seed must be at least 0, got -1."),
        ({"map": MAP, "seed": 2**53}, f"seed must be at most {client.MAX_SEED}, got {2**53}."),
        ({"map": MAP, "seed": 10**20}, f"seed must be at most {client.MAX_SEED}, got {10**20}."),
        (
            {"map": MAP, "seed": 9 * 10**19},
            f"seed must be at most {client.MAX_SEED}, got {9 * 10**19}.",
        ),
        ({"map": MAP, "seed": 1.5}, "seed must be an integer."),
        ({"map": MAP, "seed": "1"}, "seed must be an integer."),
        ({"map": MAP, "seed": 1, "extra": 0}, 'reset has an unknown param "extra".'),
        ({"map": MAP, "seed": 1, "settings": []}, "settings must be an object."),
        ({"map": MAP, "seed": 1, "settings": {"waves": False}}, 'unknown member "waves"'),
        ({"map": MAP, "seed": 1, "settings": {"mode": "pvp"}}, "mode must be one of"),
        ({"map": MAP, "seed": 1, "settings": {"mode": 1}}, "mode must be one of"),
    ],
)
def test_bad_params_are_refused_and_change_nothing(
    bridge: BridgeClient, params: dict[str, Any] | None, message: str
) -> None:
    bridge.step(1, episode=bridge.observe().episode)
    before = bridge.observe()
    with pytest.raises(client.RemoteError) as caught:
        bridge.call("reset", params)
    assert caught.value.code == envelope.INVALID_PARAMS
    assert message in str(caught.value)
    assert bridge.observe() == before


def test_the_largest_seed_and_zero_are_taken(bridge: BridgeClient) -> None:
    assert bridge.reset(MAP, client.MAX_SEED).seed == client.MAX_SEED
    assert bridge.reset(MAP, 0).seed == 0


def test_attack_mode_on_a_map_with_no_enemy_core_is_refused(bridge: BridgeClient) -> None:
    bridge.step(1, episode=bridge.observe().episode)
    before = bridge.observe()
    with pytest.raises(client.RemoteError, match="cannot be played in attack mode") as caught:
        bridge.reset(MAP, 0, {"mode": "attack"})
    assert caught.value.code == envelope.INVALID_PARAMS
    assert bridge.observe() == before


def test_sandbox_mode_applies_its_rules(
    mindustry_server: RunningServer, bridge: BridgeClient
) -> None:
    try:
        assert bridge.reset(MAP, 0, {"mode": "sandbox"}).settings == {"mode": "sandbox"}
        assert run_script(mindustry_server, "Vars.state.rules.infiniteResources") == "true"
    finally:
        bridge.reset(MAP, 0)
    assert run_script(mindustry_server, "Vars.state.rules.infiniteResources") == "false"


def test_a_reset_loads_a_map_when_none_is_loaded(
    mindustry_server: RunningServer, bridge: BridgeClient
) -> None:
    console(mindustry_server, "stop")
    wait_for_no_game(bridge)
    assert bridge.reset(MAP, 5).observation.tick == 0
    assert bridge.step(1).tick == 1


# ---- the random sources ----

PROBE = (
    "var field = function(c, n) { var f = java.lang.Class.forName(c).getDeclaredField(n)"
    "; f.setAccessible(true); return f.getInt(null) }; "
    "var physics = function() { var w = java.lang.Class.forName('mindustry.async.PhysicsProcess')"
    ".getDeclaredField('physics'); w.setAccessible(true); var r = java.lang.Class"
    ".forName('mindustry.async.PhysicsProcess$PhysicsWorld').getDeclaredField('rand')"
    "; r.setAccessible(true); var worlds = w.get(Vars.unitPhysics); var out = []"
    "; for (var i = 0; i < worlds.length; i++) out.push(r.get(worlds[i]).nextInt()); return out }; "
    "[Mathf.rand.nextInt(), Packages.mindustry.logic.GlobalVars.rand.nextInt(), Time.time, "
    "field('mindustry.entities.EntityGroup', 'lastId'), "
    "field('mindustry.entities.Lightning', 'lastSeed')].concat(physics()).join(' ')"
)
"""A script that reads each random source and counter a reset sets, without running a tick."""


def probe_after_reset(
    mindustry_server: RunningServer, bridge: BridgeClient, seed: int
) -> list[str]:
    bridge.reset(MAP, seed)
    return run_script(mindustry_server, PROBE).split(" ")


def test_every_source_starts_the_same_for_the_same_seed(
    mindustry_server: RunningServer, bridge: BridgeClient
) -> None:
    first = probe_after_reset(mindustry_server, bridge, 9)
    # Run the game so every source and counter moves on: a wave spawns units and new ids, and
    # Time.time rises.
    bridge.step(2000)
    run_script(
        mindustry_server,
        "Vars.logic.runWave(); "
        "Lightning.create(Team.crux, Color.white, 1, 100, 100, 0, 5); Groups.unit.size()",
    )
    bridge.step(10)
    second = probe_after_reset(mindustry_server, bridge, 9)
    other = probe_after_reset(mindustry_server, bridge, 10)
    assert first == second
    _, _, time, entity_id, lightning, *physics = first
    assert len(physics) == 4, "one physics world for each collision layer"
    assert len(set(physics)) == 4, "each physics world has its own stream"
    assert time == "0"
    assert lightning == "0"
    assert int(entity_id) < 100, "entity ids start again from 0 at each reset"
    for index in (0, 1, 5, 6, 7, 8):
        assert other[index] != first[index], "another seed starts every generator elsewhere"
    assert other[2:5] == first[2:5], "the counters do not depend on the seed"


def test_each_generator_gets_its_own_stream(
    mindustry_server: RunningServer, bridge: BridgeClient
) -> None:
    # GlobalVars.rand and the physics worlds draw nothing before the first tick, so their first
    # draws after a reset are their seeds' first draws. None of them may be the run seed's own.
    own = run_script(mindustry_server, "new Rand(9).nextInt()")
    sources = probe_after_reset(mindustry_server, bridge, 9)
    assert own not in [sources[1], *sources[5:]]


def wave_units(bridge: BridgeClient, seed: int) -> tuple[client.Unit, ...]:
    """Reset, step to the tick that runs the first wave, and return the units it spawned."""
    reset = bridge.reset(MAP, seed)
    bridge.step(reset.observation.wave.countdown_ticks)
    units = bridge.observe().units
    assert units, "the first wave spawned no units"
    return units


def test_the_seed_sets_where_a_wave_spawns(slow_bridge: BridgeClient) -> None:
    # Each ground unit spawns at a random offset from its spawn point, drawn from Mathf.rand.
    first = wave_units(slow_bridge, 42)
    assert wave_units(slow_bridge, 42) == first
    assert wave_units(slow_bridge, 43) != first


STACKED_FLARES = (
    "for (var i = 0; i < 4; i++) UnitTypes.flare.spawn(Team.crux, 400, 400); Groups.unit.size()"
)
"""Four air units on exactly one spot. The physics world pushes them apart in random directions."""


def stacked_flares(
    mindustry_server: RunningServer, bridge: BridgeClient, seed: int
) -> tuple[client.Unit, ...]:
    bridge.reset(MAP, seed)
    assert run_script(mindustry_server, STACKED_FLARES) == "4"
    bridge.step(3)
    return bridge.observe().units


def test_the_seed_sets_how_the_physics_world_parts_stacked_units(
    mindustry_server: RunningServer, bridge: BridgeClient
) -> None:
    try:
        first = stacked_flares(mindustry_server, bridge, 42)
        assert len({(unit.x, unit.y) for unit in first}) > 1, "the flares never moved apart"
        assert stacked_flares(mindustry_server, bridge, 42) == first
        assert stacked_flares(mindustry_server, bridge, 43) != first
    finally:
        bridge.reset(MAP, 0)


# ---- units the old game added last ----

LEFTOVER_MAP = "Fork"


def build_one(bridge: BridgeClient, mode: str) -> None:
    """Reset and place one conveyor, which adds the builder's unit. No tick runs after it."""
    bridge.reset(LEFTOVER_MAP, 0, {"mode": mode})
    bridge.observe()
    assert bridge.place("conveyor", 151, 36, 0).accepted


def clear_leftovers(bridge: BridgeClient) -> None:
    """Run one tick, so nothing an earlier test added last is still waiting."""
    bridge.reset(LEFTOVER_MAP, 0)
    bridge.step(1)


def units_after_a_build(bridge: BridgeClient) -> list[tuple[client.Unit, ...]]:
    build_one(bridge, "survival")
    seen = []
    for _ in range(5):
        bridge.step(1)
        seen.append(bridge.observe().units)
    assert seen[0], "the build added no unit"
    return seen


@pytest.mark.parametrize("mode", ["survival", "sandbox"])
def test_a_build_no_tick_followed_leaves_no_body_in_the_next_game(
    slow_bridge: BridgeClient, mode: str
) -> None:
    clear_leftovers(slow_bridge)
    first = units_after_a_build(slow_bridge)
    build_one(slow_bridge, mode)
    assert units_after_a_build(slow_bridge) == first


def test_a_wave_spawned_on_the_last_tick_leaves_no_body_in_the_next_game(
    slow_bridge: BridgeClient,
) -> None:
    def to_the_first_wave() -> None:
        reset = slow_bridge.reset(LEFTOVER_MAP, 0)
        slow_bridge.step(reset.observation.wave.countdown_ticks)
        assert slow_bridge.observe().units, "the first wave spawned no units"

    def units_after_the_wave() -> list[tuple[client.Unit, ...]]:
        to_the_first_wave()
        seen = []
        for _ in range(5):
            slow_bridge.step(1)
            seen.append(slow_bridge.observe().units)
        return seen

    clear_leftovers(slow_bridge)
    first = units_after_the_wave()
    # This game ends on the tick that spawns the wave, so no physics step has taken its units.
    to_the_first_wave()
    assert units_after_the_wave() == first


# ---- what the old game's regen projectors were about to heal ----

MEND_MAP = "Domain"
"""The only built-in map where the game lets the team build a regen projector."""

MEND_SPOT = (163, 87)
"""The first projector's tile. The ground around it is flat and empty."""

MEND_WALL_HEALTH = 50.0

MEND_LEFT = (
    "var f = java.lang.Class.forName('mindustry.world.blocks.defense.RegenProjector')"
    ".getDeclaredField('mendMap'); f.setAccessible(true); f.get(null).size"
)
"""A script that counts the heals written down for the next tick."""


def build_now(bridge: BridgeClient, block: str, x: int, y: int) -> None:
    """Place a block and run the game until it stands."""
    assert bridge.place(block, x, y, 0).accepted
    for _ in range(200):
        bridge.step(5)
        if (block, x, y) in {(b.block, b.x, b.y) for b in bridge.observe().buildings}:
            return
    pytest.fail(f"{block} was never built")


def start_with_a_damaged_wall(running: RunningServer, bridge: BridgeClient) -> tuple[int, int]:
    """Reset, build one wall, damage it, and return its tile."""
    bridge.reset(MEND_MAP, 0, {"mode": "sandbox"})
    x, y = MEND_SPOT[0] + 2, MEND_SPOT[1] - 1
    build_now(bridge, "beryllium-wall", x, y)
    run_script(running, f"Vars.world.build({x}, {y}).health = {MEND_WALL_HEALTH}; 1")
    return x, y


def wall_beside_an_idle_projector(running: RunningServer, bridge: BridgeClient) -> list[float]:
    """Play a game with a damaged wall and one projector that has no power, so nothing in this
    game heals the wall. Return the wall's health after each of the last ticks."""
    wall = start_with_a_damaged_wall(running, bridge)
    build_now(bridge, "regen-projector", *MEND_SPOT)
    seen = []
    for _ in range(5):
        bridge.step(1)
        seen += [b.health for b in bridge.observe().buildings if (b.x, b.y) == wall]
    return seen


def stop_while_two_projectors_heal(running: RunningServer, bridge: BridgeClient) -> None:
    """Play a game in which two running projectors heal the same wall, and stop part way."""
    x, y = MEND_SPOT
    wall = start_with_a_damaged_wall(running, bridge)
    build_now(bridge, "power-source", x + 2, y + 1)
    build_now(bridge, "liquid-source", x + 2, y)
    run_script(running, f"Vars.world.build({x + 2}, {y}).configure(Liquids.hydrogen); 1")
    build_now(bridge, "regen-projector", x, y)
    build_now(bridge, "regen-projector", x + 4, y)
    bridge.step(10)
    (health,) = [b.health for b in bridge.observe().buildings if (b.x, b.y) == wall]
    assert health > MEND_WALL_HEALTH, "the projectors healed nothing"
    assert run_script(running, MEND_LEFT) == "1", "the last tick left no heal behind"


def test_a_heal_the_old_game_had_waiting_is_not_given_to_the_next_one(
    fresh_server: RunningServer,
) -> None:
    with BridgeClient.connect(fresh_server.port, timeout=STEP_READ_TIMEOUT_SECONDS) as bridge:
        first = wall_beside_an_idle_projector(fresh_server, bridge)
        assert first == [MEND_WALL_HEALTH] * 5
        stop_while_two_projectors_heal(fresh_server, bridge)
        assert wall_beside_an_idle_projector(fresh_server, bridge) == first


# ---- the test maps ----


@pytest.mark.parametrize("test_map", maps.TEST_MAPS, ids=lambda m: m.name)
def test_each_test_map_resets_twice_to_the_same_first_observation(
    slow_bridge: BridgeClient, test_map: maps.BuiltInMap
) -> None:
    settings = {"mode": test_map.mode}
    first = raw_reset(slow_bridge, {"map": test_map.name, "seed": 7, "settings": settings})
    slow_bridge.step(300, episode=first["observation"]["episode"])
    second = raw_reset(slow_bridge, {"map": test_map.name, "seed": 7, "settings": settings})
    assert first["map"] == test_map.name
    assert first["observation"]["tick"] == 0
    assert first["observation"]["core"] is not None
    assert_only_the_episode_moved_on(first, second)


# The ground setting. The server's own console is the second source: it asks the game about each
# tile with its own script, so a mistake in the plugin's Ground class does not repeat there.

GROUND_SCRIPT = (
    "(function () { var open = '', item = ''; "
    "var belt = Vars.state.getPlanet() == Planets.erekir ? Blocks.duct : Blocks.conveyor; "
    "for (var y = 0; y < Vars.world.height(); y++) "
    "for (var x = 0; x < Vars.world.width(); x++) { "
    "var drop = Vars.world.tile(x, y).drop(); "
    "open += Build.validPlace(belt, Vars.state.rules.defaultTeam, x, y, 0) ? '1' : '0'; "
    "item += drop == null ? '-' : String.fromCharCode(65 + drop.id); } "
    "Log.info('bulwark-ground ' + open + ' ' + item + ' ' + "
    "Vars.content.items().toString(',') + ' end'); })()"
)


def test_a_reset_without_the_ground_setting_has_no_ground(slow_bridge: BridgeClient) -> None:
    result = raw_reset(slow_bridge, {"map": MAP, "seed": 0})
    assert result["settings"] == {"mode": "survival"}
    assert "ground" not in result["observation"]
    result = raw_reset(slow_bridge, {"map": MAP, "seed": 0, "settings": {"ground": False}})
    assert result["settings"] == {"mode": "survival"}
    assert "ground" not in result["observation"]


def test_a_ground_setting_that_is_not_a_boolean_is_refused(slow_bridge: BridgeClient) -> None:
    with pytest.raises(client.RemoteError, match="ground must be true or false"):
        raw_reset(slow_bridge, {"map": MAP, "seed": 0, "settings": {"ground": "yes"}})


@pytest.mark.parametrize("map_name", ["Maze", "Fork", "Glacier", "Domain"])
def test_the_ground_matches_the_games_own_answer_tile_for_tile(
    mindustry_server: RunningServer, slow_bridge: BridgeClient, map_name: str
) -> None:
    result = slow_bridge.reset(map_name, 0, {"ground": True})
    assert result.settings == {"mode": "survival", "ground": True}
    ground = result.observation.ground
    assert ground is not None
    seen = len(mindustry_server.log)
    benchmark.run_console_script(mindustry_server.process, mindustry_server.log, GROUND_SCRIPT)
    line = next(line for line in mindustry_server.log[seen:] if "bulwark-ground " in line)
    open_text, item_text, names = line.split("bulwark-ground ", 1)[1].split(" end")[0].split(" ")
    game_items = names.split(",")
    assert len(open_text) == len(item_text) == ground.width * ground.height
    # A map whose planet does not have the block asked about would read as shut on every tile.
    assert "1" in open_text
    for y in range(ground.height):
        for x in range(ground.width):
            at = y * ground.width + x
            assert ground.is_open(x, y) == (open_text[at] == "1"), (x, y)
            letter = item_text[at]
            expected = None if letter == "-" else game_items[ord(letter) - 65]
            assert ground.item_at(x, y) == expected, (x, y)
