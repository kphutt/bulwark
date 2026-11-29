"""Unit tests for reading an observe result. None of them starts a server."""

import copy
import json
import socket
from collections.abc import Iterator
from typing import Any

import pytest

from bulwark_mindustry import client, envelope, framing
from bulwark_mindustry.client import BridgeClient, Building, Core, Observation, Wave


def sample() -> dict[str, Any]:
    """An observe result in the shape the protocol reference gives."""
    return {
        "tick": 240,
        "team": "sharded",
        "wave": {"number": 1, "countdown_ticks": 7080, "counting": True},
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
    }


def test_a_full_result_reads_into_an_observation() -> None:
    observation = client.parse_observation(sample())
    assert observation == Observation(
        tick=240,
        team="sharded",
        wave=Wave(number=1, countdown_ticks=7080, counting=True),
        core=Core(
            block="core-shard", x=50, y=40, health=1100.0, items={"copper": 300, "lead": 200}
        ),
        buildings=(
            Building(block="duo", x=52, y=39, rotation=0, health=110.0, team="sharded"),
            Building(block="core-shard", x=50, y=40, rotation=0, health=1100.0, team="sharded"),
            Building(block="conveyor", x=51, y=40, rotation=3, health=45.0, team="sharded"),
            Building(block="copper-wall", x=0, y=90, rotation=0, health=1.5, team="derelict"),
        ),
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
    result["wave"] = {"number": 7, "countdown_ticks": 0, "counting": False}
    observation = client.parse_observation(result)
    assert observation.core is None
    assert observation.buildings == ()
    assert observation.wave == Wave(number=7, countdown_ticks=0, counting=False)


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
    ("extra member", add((), "units"), "result must be an object with the members"),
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
