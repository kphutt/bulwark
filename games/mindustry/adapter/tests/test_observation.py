"""Unit tests for reading an observe result. None of them starts a server."""

import base64
import copy
import json
import re
import socket
from collections.abc import Iterator
from dataclasses import FrozenInstanceError
from typing import Any

import pytest

from bulwark_mindustry import client, envelope, framing
from bulwark_mindustry.client import (
    BridgeClient,
    Building,
    ComingWave,
    Core,
    Enemy,
    Observation,
    Unit,
    Wave,
)


def coming(first: int) -> list[dict[str, Any]]:
    """Ten coming waves from wave `first`: two daggers and a flare in the first, none after."""
    waves: list[dict[str, Any]] = [{"number": first + i, "enemies": []} for i in range(10)]
    waves[0]["enemies"] = [
        {"type": "dagger", "team": "crux", "count": 2},
        {"type": "flare", "team": "crux", "count": 1},
    ]
    return waves


def sample() -> dict[str, Any]:
    """An observe result in the shape the protocol reference gives."""
    return {
        "tick": 240,
        "team": "sharded",
        "wave": {"number": 1, "countdown_ticks": 7080, "counting": True, "coming": coming(1)},
        "core": {
            "block": "core-shard",
            "x": 50,
            "y": 40,
            "health": 1100.0,
            "items": {"copper": 300, "lead": 200},
        },
        "buildings": [
            {"block": "duo", "x": 52, "y": 39, "rotation": 0, "health": 110.0, "team": "sharded"},
            {
                "block": "core-shard",
                "x": 50,
                "y": 40,
                "rotation": 0,
                "health": 1100.0,
                "team": "sharded",
            },
            {"block": "conveyor", "x": 51, "y": 40, "rotation": 3, "health": 45, "team": "sharded"},
            {
                "block": "copper-wall",
                "x": 0,
                "y": 90,
                "rotation": 0,
                "health": 1.5,
                "team": "derelict",
            },
        ],
        "units": [
            {"type": "dagger", "x": 10.5, "y": -0.25, "health": 130.0, "team": "crux"},
            {"type": "dagger", "x": 3.0, "y": 20.0, "health": 130.0, "team": "crux"},
            {"type": "flare", "x": 3.0, "y": 20.0, "health": 70.0, "team": "crux"},
            {"type": "flare", "x": 3.0, "y": 20.0, "health": 70.0, "team": "crux"},
            {"type": "mono", "x": 3.0, "y": 20.0, "health": 100, "team": "sharded"},
        ],
        "episode": 3,
    }


COMING = tuple(ComingWave(number=n, enemies=()) for n in range(2, 11))


def test_a_full_result_reads_into_an_observation() -> None:
    observation = client.parse_observation(sample())
    assert observation == Observation(
        tick=240,
        team="sharded",
        wave=Wave(
            number=1,
            countdown_ticks=7080,
            counting=True,
            coming=(
                ComingWave(
                    number=1,
                    enemies=(
                        Enemy(type="dagger", team="crux", count=2),
                        Enemy(type="flare", team="crux", count=1),
                    ),
                ),
                *COMING,
            ),
        ),
        core=Core(
            block="core-shard", x=50, y=40, health=1100.0, items={"copper": 300, "lead": 200}
        ),
        buildings=(
            Building(block="duo", x=52, y=39, rotation=0, health=110.0, team="sharded"),
            Building(block="core-shard", x=50, y=40, rotation=0, health=1100.0, team="sharded"),
            Building(block="conveyor", x=51, y=40, rotation=3, health=45.0, team="sharded"),
            Building(block="copper-wall", x=0, y=90, rotation=0, health=1.5, team="derelict"),
        ),
        units=(
            Unit(type="dagger", x=10.5, y=-0.25, health=130.0, team="crux"),
            Unit(type="dagger", x=3.0, y=20.0, health=130.0, team="crux"),
            Unit(type="flare", x=3.0, y=20.0, health=70.0, team="crux"),
            Unit(type="flare", x=3.0, y=20.0, health=70.0, team="crux"),
            Unit(type="mono", x=3.0, y=20.0, health=100.0, team="sharded"),
        ),
        episode=3,
    )


def test_items_keep_their_order() -> None:
    result = sample()
    result["core"]["items"] = {"lead": 1, "copper": 2}
    core = client.parse_observation(result).core
    assert core is not None
    assert list(core.items) == ["lead", "copper"]


def test_an_integer_health_reads_as_a_float() -> None:
    building = client.parse_observation(sample()).buildings[2]
    assert isinstance(building.health, float)


def test_a_team_with_no_core_and_no_buildings_reads() -> None:
    result = sample()
    result["core"] = None
    result["buildings"] = []
    result["units"] = []
    result["wave"] = {"number": 7, "countdown_ticks": 0, "counting": False, "coming": coming(7)}
    observation = client.parse_observation(result)
    assert observation.core is None
    assert observation.buildings == ()
    assert observation.units == ()
    assert observation.wave.number == 7
    assert [w.number for w in observation.wave.coming] == list(range(7, 17))


def test_a_core_with_no_items_reads() -> None:
    result = sample()
    result["core"]["items"] = {}
    core = client.parse_observation(result).core
    assert core is not None
    assert core.items == {}


def test_rotation_three_is_the_largest() -> None:
    result = sample()
    result["buildings"][0]["rotation"] = 3
    assert client.parse_observation(result).buildings[0].rotation == 3


def test_position_zero_is_allowed() -> None:
    result = sample()
    result["core"]["x"] = 0
    result["core"]["y"] = 0
    result["buildings"] = [
        {"block": "duo", "x": 0, "y": 0, "rotation": 0, "health": 1.0, "team": "sharded"}
    ]
    observation = client.parse_observation(result)
    assert observation.buildings[0].x == 0


def change(path: tuple[str | int, ...], value: Any) -> dict[str, Any]:
    """The sample, with the value at path replaced."""
    result = sample()
    target: Any = result
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    return result


def remove(path: tuple[str | int, ...]) -> dict[str, Any]:
    result = sample()
    target: Any = result
    for key in path[:-1]:
        target = target[key]
    del target[path[-1]]
    return result


def add(path: tuple[str | int, ...], name: str) -> dict[str, Any]:
    result = sample()
    target: Any = result
    for key in path:
        target = target[key]
    target[name] = 1
    return result


def reorder(path: tuple[str | int, ...]) -> dict[str, Any]:
    """The sample, with the object at path's first two members swapped."""
    result = sample()
    target: Any = result
    for key in path:
        target = target[key]
    keys = list(target)
    keys[0], keys[1] = keys[1], keys[0]
    swapped = {key: target[key] for key in keys}
    target.clear()
    target.update(swapped)
    return result


BAD_RESULTS: list[tuple[str, Any, str]] = [
    ("not an object", [], "result must be an object"),
    ("null", None, "result must be an object"),
    ("no tick", remove(("tick",)), "result must be an object with the members"),
    ("extra member", add((), "paths"), "result must be an object with the members"),
    ("no units", remove(("units",)), "result must be an object with the members"),
    ("no episode", remove(("episode",)), "result must be an object with the members"),
    ("negative episode", change(("episode",), -1), "episode must be a whole number"),
    ("fractional episode", change(("episode",), 1.5), "episode must be a whole number"),
    ("bool episode", change(("episode",), True), "episode must be a whole number"),
    ("string episode", change(("episode",), "3"), "episode must be a whole number"),
    ("members out of order", reorder(()), "result must be an object with the members"),
    ("negative tick", change(("tick",), -1), "tick must be a whole number"),
    ("fractional tick", change(("tick",), 1.0), "tick must be a whole number"),
    ("bool tick", change(("tick",), True), "tick must be a whole number"),
    ("empty team", change(("team",), ""), "team must be a non-empty string"),
    ("number team", change(("team",), 1), "team must be a non-empty string"),
    ("wave not an object", change(("wave",), 1), "wave must be an object"),
    ("wave missing a member", remove(("wave", "counting")), "wave must be an object with"),
    ("wave members out of order", reorder(("wave",)), "wave must be an object with"),
    ("bool wave number", change(("wave", "number"), False), "wave number must be a whole"),
    ("negative countdown", change(("wave", "countdown_ticks"), -1), "countdown_ticks must be"),
    ("float countdown", change(("wave", "countdown_ticks"), 7.5), "countdown_ticks must be"),
    ("counting as a number", change(("wave", "counting"), 1), "counting must be true or false"),
    ("no coming", remove(("wave", "coming")), "wave must be an object with"),
    ("coming not a list", change(("wave", "coming"), {}), "coming must be an array, got"),
    (
        "nine coming",
        change(("wave", "coming"), coming(1)[:9]),
        "wave coming must be an array of 10",
    ),
    ("eleven coming", change(("wave", "coming"), coming(1) + coming(11)[:1]), "array of 10"),
    ("coming not an object", change(("wave", "coming", 3), 4), "coming wave 3 must be an object"),
    ("coming extra", add(("wave", "coming", 0), "ticks"), "coming wave 0 must be an object with"),
    ("coming reordered", reorder(("wave", "coming", 0)), "coming wave 0 must be an object with"),
    ("coming starts late", change(("wave", "coming"), coming(2)), "coming wave 0 number must be 1"),
    ("coming skips", change(("wave", "coming", 5, "number"), 7), "coming wave 5 number must be 6"),
    ("coming bool", change(("wave", "coming", 0, "number"), True), "wave 0 number must be a whole"),
    ("enemies not a list", change(("wave", "coming", 0, "enemies"), {}), "enemies must be an arr"),
    ("enemy not an object", change(("wave", "coming", 0, "enemies", 1), 1), "enemy 1 must be an"),
    ("enemy reordered", reorder(("wave", "coming", 0, "enemies", 0)), "enemy 0 must be an object"),
    ("enemy extra", add(("wave", "coming", 0, "enemies", 1), "shields"), "enemy 1 must be an obj"),
    ("enemy no type", change(("wave", "coming", 0, "enemies", 0, "type"), ""), "enemy 0 type"),
    ("enemy no team", change(("wave", "coming", 0, "enemies", 0, "team"), 3), "enemy 0 team"),
    ("enemy zero", change(("wave", "coming", 0, "enemies", 0, "count"), 0), "count must be above"),
    ("enemy negative", change(("wave", "coming", 0, "enemies", 1, "count"), -1), "count must be a"),
    ("enemy float", change(("wave", "coming", 0, "enemies", 1, "count"), 1.0), "count must be a"),
    ("core not an object", change(("core",), []), "core must be an object"),
    ("core missing items", remove(("core", "items")), "core must be an object with"),
    ("core members out of order", reorder(("core",)), "core must be an object with"),
    ("core with an extra member", add(("core",), "team"), "core must be an object with"),
    ("empty core block", change(("core", "block"), ""), "core block must be a non-empty"),
    ("negative core x", change(("core", "x"), -1), "core x must be a whole number"),
    ("fractional core y", change(("core", "y"), 1.5), "core y must be a whole number"),
    ("string core health", change(("core", "health"), "1100"), "core health must be a number"),
    ("bool core health", change(("core", "health"), True), "core health must be a number"),
    ("items as a list", change(("core", "items"), []), "core items must be an object"),
    ("empty item name", change(("core", "items"), {"": 1}), "core item name must be a non-empty"),
    ("zero item amount", change(("core", "items", "copper"), 0), "core item copper must be above"),
    ("negative item", change(("core", "items", "lead"), -1), "core item lead must be a whole"),
    ("float item", change(("core", "items", "lead"), 1.0), "core item lead must be a whole"),
    ("buildings not a list", change(("buildings",), {}), "buildings must be an array"),
    ("building not an object", change(("buildings", 1), "duo"), "building 1 must be an object"),
    ("building missing team", remove(("buildings", 0, "team")), "building 0 must be an object"),
    ("building out of order", reorder(("buildings", 2)), "building 2 must be an object with"),
    ("building extra", add(("buildings", 3), "size"), "building 3 must be an object with"),
    ("empty block", change(("buildings", 0, "block"), ""), "building 0 block must be a non-empty"),
    ("negative x", change(("buildings", 3, "x"), -1), "building 3 x must be a whole number"),
    ("float y", change(("buildings", 0, "y"), 39.0), "building 0 y must be a whole number"),
    ("rotation 4", change(("buildings", 0, "rotation"), 4), "building 0 rotation must be from 0"),
    ("negative rotation", change(("buildings", 0, "rotation"), -1), "rotation must be a whole"),
    ("bool rotation", change(("buildings", 0, "rotation"), True), "rotation must be a whole"),
    ("null health", change(("buildings", 1, "health"), None), "building 1 health must be a num"),
    ("empty team", change(("buildings", 2, "team"), ""), "building 2 team must be a non-empty"),
    ("units not a list", change(("units",), {}), "units must be an array"),
    ("unit not an object", change(("units", 0), "dagger"), "unit 0 must be an object"),
    ("unit missing health", remove(("units", 1, "health")), "unit 1 must be an object with"),
    ("unit reordered", reorder(("units", 2)), "unit 2 must be an object with"),
    ("unit extra", add(("units", 4), "shield"), "unit 4 must be an object with"),
    ("unit empty type", change(("units", 0, "type"), ""), "unit 0 type must be a non-empty"),
    ("unit string x", change(("units", 0, "x"), "10.5"), "unit 0 x must be a number"),
    ("unit bool y", change(("units", 0, "y"), False), "unit 0 y must be a number"),
    ("unit null health", change(("units", 3, "health"), None), "unit 3 health must be a number"),
    ("unit empty team", change(("units", 4, "team"), ""), "unit 4 team must be a non-empty"),
]


@pytest.mark.parametrize(
    ("result", "message"),
    [pytest.param(result, message, id=name) for name, result, message in BAD_RESULTS],
)
def test_a_malformed_result_is_refused(result: Any, message: str) -> None:
    with pytest.raises(envelope.ProtocolError, match=message):
        client.parse_observation(result)


def swap_buildings(first: int, second: int) -> dict[str, Any]:
    result = sample()
    buildings = result["buildings"]
    buildings[first], buildings[second] = buildings[second], buildings[first]
    return result


@pytest.mark.parametrize(
    "result",
    [
        pytest.param(swap_buildings(0, 1), id="a lower row after a higher one"),
        pytest.param(swap_buildings(1, 2), id="a lower column after a higher one, same row"),
        pytest.param(
            change(("buildings", 2), copy.deepcopy(sample()["buildings"][1])), id="one tile twice"
        ),
    ],
)
def test_buildings_out_of_tile_order_are_refused(result: dict[str, Any]) -> None:
    with pytest.raises(envelope.ProtocolError, match="buildings must be in tile order"):
        client.parse_observation(result)


def test_units_on_one_spot_sort_by_type_before_team() -> None:
    result = sample()
    result["units"][1]["team"] = "sharded"
    units = client.parse_observation(result).units
    assert [(u.type, u.team) for u in units[1:3]] == [("dagger", "sharded"), ("flare", "crux")]


def test_units_may_stand_off_the_map_and_between_tiles() -> None:
    # An air unit can stand up to a tile past the map's edge, so x and y can be below 0.
    unit = client.parse_observation(sample()).units[0]
    assert (unit.x, unit.y) == (10.5, -0.25)
    assert isinstance(client.parse_observation(sample()).units[4].health, float)


def swap_units(first: int, second: int) -> dict[str, Any]:
    result = sample()
    units = result["units"]
    units[first], units[second] = units[second], units[first]
    return result


def unit_field(index: int, name: str, value: Any) -> dict[str, Any]:
    return change(("units", index, name), value)


@pytest.mark.parametrize(
    "result",
    [
        pytest.param(swap_units(0, 1), id="a higher row before a lower one"),
        pytest.param(unit_field(1, "x", 3.5), id="a higher column before a lower one, same row"),
        pytest.param(swap_units(1, 2), id="a later type before an earlier one, same tile"),
        pytest.param(unit_field(2, "team", "sharded"), id="a later team first, same type"),
        pytest.param(unit_field(2, "health", 71.0), id="more health first, same team"),
    ],
)
def test_units_out_of_order_are_refused(result: dict[str, Any]) -> None:
    with pytest.raises(envelope.ProtocolError, match="units must be sorted by y, x, type, team"):
        client.parse_observation(result)


def enemies(*pairs: tuple[str, str]) -> dict[str, Any]:
    result = sample()
    result["wave"]["coming"][0]["enemies"] = [
        {"type": kind, "team": team, "count": 1} for kind, team in pairs
    ]
    return result


def test_enemies_sort_by_type_before_team() -> None:
    pairs = [("dagger", "crux"), ("dagger", "sharded"), ("flare", "crux")]
    wave = client.parse_observation(enemies(*pairs)).wave
    assert [(e.type, e.team) for e in wave.coming[0].enemies] == pairs


@pytest.mark.parametrize(
    "result",
    [
        pytest.param(enemies(("flare", "crux"), ("dagger", "crux")), id="a later type first"),
        pytest.param(enemies(("dagger", "sharded"), ("dagger", "crux")), id="a later team first"),
        pytest.param(enemies(("dagger", "crux"), ("dagger", "crux")), id="one pair twice"),
    ],
)
def test_enemies_out_of_order_are_refused(result: dict[str, Any]) -> None:
    with pytest.raises(
        envelope.ProtocolError, match="enemies must be sorted by type and then team"
    ):
        client.parse_observation(result)


@pytest.fixture
def pair() -> Iterator[tuple[BridgeClient, socket.socket]]:
    ours, theirs = socket.socketpair()
    ours.settimeout(5)
    theirs.settimeout(5)
    with BridgeClient(ours) as bridge, theirs:
        yield bridge, theirs


def test_observe_sends_no_params_and_reads_the_result(
    pair: tuple[BridgeClient, socket.socket],
) -> None:
    bridge, plugin = pair
    reply = {"jsonrpc": "2.0", "id": 0, "result": sample()}
    plugin.sendall(framing.encode_frame(json.dumps(reply).encode()))
    assert bridge.observe() == client.parse_observation(sample())
    prefix = plugin.recv(4)
    body = plugin.recv(framing.decode_prefix(prefix))
    assert json.loads(body) == {"jsonrpc": "2.0", "id": 0, "method": "observe"}


def test_observe_raises_remote_error_with_no_game(
    pair: tuple[BridgeClient, socket.socket],
) -> None:
    bridge, plugin = pair
    error = {"code": client.NO_GAME, "message": "No map is loaded, so there is nothing to observe."}
    reply = {"jsonrpc": "2.0", "id": 0, "error": error}
    plugin.sendall(framing.encode_frame(json.dumps(reply).encode()))
    with pytest.raises(client.RemoteError) as caught:
        bridge.observe()
    assert caught.value.code == client.NO_GAME


def test_an_observation_the_adapter_handed_out_has_no_episode() -> None:
    result = sample()
    del result["episode"]
    handed_out = client.parse_observation(result, with_episode=False)
    assert handed_out.episode is None
    assert handed_out.tick == 240
    with pytest.raises(envelope.ProtocolError, match="members"):
        client.parse_observation(result)
    with pytest.raises(envelope.ProtocolError, match="members"):
        client.parse_observation(sample(), with_episode=False)


def test_observe_and_reset_set_the_episode_the_client_sends(
    pair: tuple[BridgeClient, socket.socket],
) -> None:
    bridge, plugin = pair
    assert bridge.episode is None
    changed = sample()
    changed["episode"] = 11
    reply = {"jsonrpc": "2.0", "id": 0, "result": changed}
    plugin.sendall(framing.encode_frame(json.dumps(reply).encode()))
    bridge.observe()
    assert bridge.episode == 11


# The ground member, which only the first observation of an episode can hold.


def ground_sample() -> dict[str, Any]:
    """A 3 by 2 map: row 0 (the bottom) is open, open with copper, and shut; row 1 is shut, then
    open with sand, then open with copper."""
    tiles = bytes([0b001, 0b011, 0b000, 0b000, 0b101, 0b011])
    return {
        "width": 3,
        "height": 2,
        "items": ["copper", "sand"],
        "tiles": base64.b64encode(tiles).decode("ascii"),
    }


def with_ground(result: dict[str, Any], ground: Any) -> dict[str, Any]:
    """The result as a reset gives it: at tick 0, with a ground member just before episode."""
    episode = result.pop("episode")
    return {**result, "tick": 0, "ground": ground, "episode": episode}


def read_first(result: dict[str, Any]) -> client.Observation:
    return client.parse_observation(result, first=True)


def test_a_result_without_ground_has_no_ground() -> None:
    assert client.parse_observation(sample()).ground is None


def test_the_ground_reads_tile_by_tile_with_row_zero_at_the_bottom() -> None:
    ground = read_first(with_ground(sample(), ground_sample())).ground
    assert ground is not None
    assert (ground.width, ground.height) == (3, 2)
    assert [[ground.is_open(x, y) for x in range(3)] for y in range(2)] == [
        [True, True, False],
        [False, True, True],
    ]
    assert [[ground.item_at(x, y) for x in range(3)] for y in range(2)] == [
        [None, "copper", None],
        [None, "sand", "copper"],
    ]


def test_the_ground_also_reads_in_an_observation_without_episode() -> None:
    result = with_ground(sample(), ground_sample())
    del result["episode"]
    ground = client.parse_observation(result, with_episode=False).ground
    assert ground is not None
    assert ground.item_at(2, 1) == "copper"


def test_a_result_that_is_not_an_object_is_refused() -> None:
    with pytest.raises(envelope.ProtocolError, match="result must be an object, got None"):
        client.parse_observation(None, first=True)


def test_the_ground_cannot_be_changed() -> None:
    ground = read_first(with_ground(sample(), ground_sample())).ground
    assert ground is not None
    with pytest.raises(FrozenInstanceError):
        ground.width = 4  # type: ignore[misc]


def test_a_tile_outside_the_ground_is_not_open_and_holds_nothing() -> None:
    ground = read_first(with_ground(sample(), ground_sample())).ground
    assert ground is not None
    for x, y in [(-1, 0), (1, -1), (3, 1), (0, 2)]:
        assert not ground.is_open(x, y)
        assert ground.item_at(x, y) is None


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"width": 0}, "ground width must be a whole number of 1 or more, got 0"),
        ({"width": "3"}, "ground width must be a whole number of 1 or more, got '3'"),
        ({"height": True}, "ground height must be a whole number of 1 or more, got True"),
        ({"items": "copper"}, "ground items must be an array, got 'copper'"),
        (
            {"items": ["copper", 4]},
            "ground items must be a list of distinct item names, got ['copper', 4]",
        ),
        (
            {"items": ["copper", "copper"]},
            "ground items must be a list of distinct item names, got ['copper', 'copper']",
        ),
        (
            {"items": ["copper", ""]},
            "ground items must be a list of distinct item names, got ['copper', '']",
        ),
        ({"tiles": 5}, "ground tiles must be a base64 string, got 5"),
        # Six good bytes with a stray sign inside, which a lenient reader would skip.
        ({"tiles": "AQMA!AAUD"}, "ground tiles must be a base64 string, got 'AQMA!AAUD'"),
        (
            {"tiles": base64.b64encode(b"\x00" * 5).decode()},
            "ground tiles must be 6 bytes (3 by 2), got 5",
        ),
        (
            {"tiles": base64.b64encode(bytes([0, 0, 0, 0, 0, 0b111])).decode()},
            "ground tiles must be item indexes up to 2, got 'a larger one'",
        ),
    ],
)
def test_a_malformed_ground_is_refused(change: dict[str, Any], message: str) -> None:
    ground = {**ground_sample(), **change}
    with pytest.raises(envelope.ProtocolError, match=re.escape(message) + "$"):
        read_first(with_ground(sample(), ground))


def test_a_ground_with_a_member_out_of_order_is_refused() -> None:
    ground = ground_sample()
    swapped = {"height": ground["height"], "width": ground["width"], **ground}
    with pytest.raises(envelope.ProtocolError, match="observation's ground must be an object with"):
        read_first(with_ground(sample(), swapped))


@pytest.mark.parametrize("ground", [None, [], "AQ=="])
def test_a_ground_that_is_not_an_object_is_refused(ground: Any) -> None:
    with pytest.raises(envelope.ProtocolError, match="observation's ground must be an object, got"):
        read_first(with_ground(sample(), ground))


def test_an_observe_reply_with_ground_is_refused_even_at_tick_zero(
    pair: tuple[BridgeClient, socket.socket],
) -> None:
    bridge, plugin = pair
    reply = {"jsonrpc": "2.0", "id": 0, "result": with_ground(sample(), ground_sample())}
    plugin.sendall(framing.encode_frame(json.dumps(reply).encode()))
    with pytest.raises(envelope.ProtocolError, match="result must be an object with the members"):
        bridge.observe()


def test_a_recorded_observation_with_ground_after_tick_zero_is_refused() -> None:
    result = {**with_ground(sample(), ground_sample()), "tick": 1}
    del result["episode"]
    message = r"ground must be left out after tick 0, got 'it at tick 1'$"
    with pytest.raises(envelope.ProtocolError, match=message):
        client.parse_observation(result, with_episode=False)
