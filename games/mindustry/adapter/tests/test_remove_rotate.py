"""Unit tests for sending remove and rotate and reading their results. None starts a server."""

import json
import socket
from collections.abc import Callable, Iterator
from typing import Any

import pytest

from bulwark_mindustry import client, envelope, framing
from bulwark_mindustry.client import BridgeClient, RemoveResult, RotateResult

from .test_client import PLUGIN_SOURCE

REFUSED = {"accepted": False, "reason": "There is no building at (5, 6) to remove."}

Parser = Callable[[Any], Any]
PARSERS = [
    pytest.param(client.parse_remove_result, RemoveResult, "remove", id="remove"),
    pytest.param(client.parse_rotate_result, RotateResult, "rotate", id="rotate"),
]


@pytest.mark.parametrize(("parse", "result_type", "method"), PARSERS)
def test_an_accepted_result_has_no_reason(parse: Parser, result_type: Any, method: str) -> None:
    assert parse({"accepted": True}) == result_type(accepted=True, reason=None)


@pytest.mark.parametrize(("parse", "result_type", "method"), PARSERS)
def test_a_refused_result_carries_its_reason(parse: Parser, result_type: Any, method: str) -> None:
    assert parse(REFUSED) == result_type(accepted=False, reason=REFUSED["reason"])


@pytest.mark.parametrize(("parse", "result_type", "method"), PARSERS)
@pytest.mark.parametrize(
    ("result", "message"),
    [
        pytest.param(None, "must be an object", id="null"),
        pytest.param([True], "must be an object", id="array"),
        pytest.param({}, "accepted must be true or false", id="empty"),
        pytest.param({"accepted": 1}, "accepted must be true or false", id="accepted 1"),
        pytest.param({"accepted": False}, "members accepted, reason", id="refused, no reason"),
        pytest.param(
            {"accepted": True, "reason": "x"}, "members accepted, in", id="accepted+reason"
        ),
        pytest.param(
            {"reason": "x", "accepted": False}, "members accepted, reason", id="reordered"
        ),
        pytest.param({"accepted": False, "reason": ""}, "non-empty string", id="empty reason"),
        pytest.param({"accepted": False, "reason": 3}, "non-empty string", id="number reason"),
    ],
)
def test_a_malformed_result_is_refused_and_names_the_method(
    parse: Parser, result_type: Any, method: str, result: Any, message: str
) -> None:
    with pytest.raises(envelope.ProtocolError, match=f"the {method} result.*{message}"):
        parse(result)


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


def reply_with(plugin: socket.socket, body: dict[str, Any]) -> None:
    plugin.sendall(framing.encode_frame(json.dumps({"jsonrpc": "2.0", "id": 0, **body}).encode()))


def test_remove_sends_x_y_and_episode_in_order(pair: tuple[BridgeClient, socket.socket]) -> None:
    bridge, plugin = pair
    reply_with(plugin, {"result": {"accepted": True}})
    assert bridge.remove(12, 34, 5) == RemoveResult(accepted=True, reason=None)
    request = sent_request(plugin)
    assert request["method"] == "remove"
    assert request["params"] == {"x": 12, "y": 34, "episode": 5}
    assert list(request["params"]) == ["x", "y", "episode"]


def test_rotate_sends_x_y_rotation_and_episode_in_order(
    pair: tuple[BridgeClient, socket.socket],
) -> None:
    bridge, plugin = pair
    reply_with(plugin, {"result": {"accepted": True}})
    assert bridge.rotate(12, 34, 3, 5) == RotateResult(accepted=True, reason=None)
    request = sent_request(plugin)
    assert request["method"] == "rotate"
    assert request["params"] == {"x": 12, "y": 34, "rotation": 3, "episode": 5}
    assert list(request["params"]) == ["x", "y", "rotation", "episode"]


def test_remove_returns_a_refusal_without_raising(pair: tuple[BridgeClient, socket.socket]) -> None:
    bridge, plugin = pair
    reply_with(plugin, {"result": REFUSED})
    result = bridge.remove(5, 6, 5)
    assert not result.accepted
    assert result.reason == REFUSED["reason"]


def test_rotate_returns_a_refusal_without_raising(pair: tuple[BridgeClient, socket.socket]) -> None:
    bridge, plugin = pair
    reply_with(
        plugin, {"result": {"accepted": False, "reason": "duo at (1, 2) cannot be rotated."}}
    )
    result = bridge.rotate(1, 2, 0, 5)
    assert result == RotateResult(accepted=False, reason="duo at (1, 2) cannot be rotated.")


def test_remove_and_rotate_raise_remote_error_for_bad_params(
    pair: tuple[BridgeClient, socket.socket],
) -> None:
    bridge, plugin = pair
    error = {"code": envelope.INVALID_PARAMS, "message": "rotation must be at most 3, got 4."}
    reply_with(plugin, {"error": error})
    with pytest.raises(client.RemoteError) as caught:
        bridge.rotate(1, 2, 4, 5)
    assert caught.value.code == envelope.INVALID_PARAMS


def test_remove_refuses_a_malformed_result(pair: tuple[BridgeClient, socket.socket]) -> None:
    bridge, plugin = pair
    reply_with(plugin, {"result": {"accepted": False}})
    with pytest.raises(envelope.ProtocolError, match="the remove result"):
        bridge.remove(1, 2, 5)


def test_the_plugin_dispatches_both_messages() -> None:
    # The adapter sends these names, so Methods.java must route them.
    source = (PLUGIN_SOURCE / "Methods.java").read_text(encoding="utf-8")
    assert 'case "remove" -> construction.remove(' in source
    assert 'case "rotate" -> construction.rotate(' in source


def test_remove_and_rotate_send_the_episode_the_client_last_read(
    pair: tuple[BridgeClient, socket.socket],
) -> None:
    bridge, plugin = pair
    bridge.episode = 4
    reply_with(plugin, {"result": {"accepted": True}})
    bridge.remove(1, 2)
    assert sent_request(plugin)["params"] == {"x": 1, "y": 2, "episode": 4}
    plugin.sendall(
        framing.encode_frame(
            json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"accepted": True}}).encode()
        )
    )
    bridge.rotate(1, 2, 3)
    assert sent_request(plugin)["params"] == {"x": 1, "y": 2, "rotation": 3, "episode": 4}


def test_remove_and_rotate_with_no_episode_known_raise_before_sending(
    pair: tuple[BridgeClient, socket.socket],
) -> None:
    bridge, _ = pair
    with pytest.raises(ValueError, match="give an episode"):
        bridge.remove(1, 2)
    with pytest.raises(ValueError, match="give an episode"):
        bridge.rotate(1, 2, 0)
