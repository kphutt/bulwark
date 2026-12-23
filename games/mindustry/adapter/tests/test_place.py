"""Unit tests for sending place and reading its result. None of them starts a server."""

import json
import socket
from collections.abc import Iterator
from typing import Any

import pytest

from bulwark_mindustry import client, envelope, framing
from bulwark_mindustry.client import BridgeClient, PlaceResult

from .test_client import java_constant

REFUSED = {"accepted": False, "reason": "duo costs 35 copper, but the core has 20."}


def test_an_accepted_result_has_no_reason() -> None:
    assert client.parse_place_result({"accepted": True}) == PlaceResult(accepted=True, reason=None)


def test_a_refused_result_carries_its_reason() -> None:
    assert client.parse_place_result(REFUSED) == PlaceResult(
        accepted=False, reason="duo costs 35 copper, but the core has 20."
    )


@pytest.mark.parametrize(
    ("result", "message"),
    [
        pytest.param(None, "place result must be an object", id="null"),
        pytest.param([True], "place result must be an object", id="array"),
        pytest.param({}, "accepted must be true or false", id="empty"),
        pytest.param({"accepted": 1}, "accepted must be true or false", id="accepted 1"),
        pytest.param({"accepted": "yes"}, "accepted must be true or false", id="accepted string"),
        pytest.param({"accepted": None}, "accepted must be true or false", id="accepted null"),
        pytest.param({"accepted": False}, "members accepted, reason", id="refused, no reason"),
        pytest.param(
            {"accepted": True, "reason": "x"}, "members accepted, in that", id="accepted, reason"
        ),
        pytest.param(
            {"reason": "x", "accepted": False}, "members accepted, reason", id="reason first"
        ),
        pytest.param(
            {"accepted": False, "reason": "x", "extra": 1},
            "members accepted, reason",
            id="extra member",
        ),
        pytest.param({"accepted": True, "extra": 1}, "members accepted, in", id="accepted, extra"),
        pytest.param({"accepted": False, "reason": ""}, "non-empty string", id="empty reason"),
        pytest.param({"accepted": False, "reason": None}, "non-empty string", id="null reason"),
        pytest.param({"accepted": False, "reason": 3}, "non-empty string", id="number reason"),
    ],
)
def test_a_malformed_result_is_refused(result: Any, message: str) -> None:
    with pytest.raises(envelope.ProtocolError, match=message):
        client.parse_place_result(result)


@pytest.fixture
def pair() -> Iterator[tuple[BridgeClient, socket.socket]]:
    ours, theirs = socket.socketpair()
    ours.settimeout(5)
    theirs.settimeout(5)
    with BridgeClient(ours) as bridge, theirs:
        yield bridge, theirs


def sent_request(plugin: socket.socket) -> Any:
    prefix = plugin.recv(4)
    return json.loads(plugin.recv(framing.decode_prefix(prefix)))


def test_place_sends_all_five_params_in_order(pair: tuple[BridgeClient, socket.socket]) -> None:
    bridge, plugin = pair
    reply = {"jsonrpc": "2.0", "id": 0, "result": {"accepted": True}}
    plugin.sendall(framing.encode_frame(json.dumps(reply).encode()))
    assert bridge.place("conveyor", 12, 34, 3, 5) == PlaceResult(accepted=True, reason=None)
    request = sent_request(plugin)
    assert request == {
        "jsonrpc": "2.0",
        "id": 0,
        "method": "place",
        "params": {"block": "conveyor", "x": 12, "y": 34, "rotation": 3, "episode": 5},
    }
    assert list(request["params"]) == ["block", "x", "y", "rotation", "episode"]


def test_place_returns_a_refusal_without_raising(pair: tuple[BridgeClient, socket.socket]) -> None:
    bridge, plugin = pair
    reply = {"jsonrpc": "2.0", "id": 0, "result": REFUSED}
    plugin.sendall(framing.encode_frame(json.dumps(reply).encode()))
    result = bridge.place("duo", 1, 2, 0, 5)
    assert not result.accepted
    assert result.reason == REFUSED["reason"]


def test_place_raises_remote_error_for_bad_params(pair: tuple[BridgeClient, socket.socket]) -> None:
    bridge, plugin = pair
    error = {"code": envelope.INVALID_PARAMS, "message": 'There is no block named "dou".'}
    reply = {"jsonrpc": "2.0", "id": 0, "error": error}
    plugin.sendall(framing.encode_frame(json.dumps(reply).encode()))
    with pytest.raises(client.RemoteError) as caught:
        bridge.place("dou", 1, 2, 0, 5)
    assert caught.value.code == envelope.INVALID_PARAMS


def test_place_refuses_a_malformed_result(pair: tuple[BridgeClient, socket.socket]) -> None:
    bridge, plugin = pair
    reply = {"jsonrpc": "2.0", "id": 0, "result": {"accepted": False}}
    plugin.sendall(framing.encode_frame(json.dumps(reply).encode()))
    with pytest.raises(envelope.ProtocolError, match="members accepted, reason"):
        bridge.place("duo", 1, 2, 0, 5)


def test_the_plugin_and_adapter_agree_on_the_largest_coordinate() -> None:
    # Construction.java sets it to Short.MAX_VALUE, because Mindustry keeps tile coordinates in
    # shorts.
    assert java_constant("Construction.java", "MAX_COORDINATE") == "Short.MAX_VALUE"
    assert client.MAX_COORDINATE == 2**15 - 1


def test_place_sends_the_episode_the_client_last_read(
    pair: tuple[BridgeClient, socket.socket],
) -> None:
    bridge, plugin = pair
    bridge.episode = 9
    reply = {"jsonrpc": "2.0", "id": 0, "result": {"accepted": True}}
    plugin.sendall(framing.encode_frame(json.dumps(reply).encode()))
    bridge.place("duo", 1, 2, 0)
    assert sent_request(plugin)["params"]["episode"] == 9


def test_place_with_no_episode_known_and_none_given_raises_before_sending(
    pair: tuple[BridgeClient, socket.socket],
) -> None:
    bridge, plugin = pair
    with pytest.raises(ValueError, match="give an episode") as raised:
        bridge.place("duo", 1, 2, 0)
    assert str(raised.value) == "this client has read no observation, so give an episode"
    plugin.setblocking(False)
    with pytest.raises(BlockingIOError):
        plugin.recv(4)
