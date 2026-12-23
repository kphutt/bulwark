"""Unit tests for the bridge client, over a local socket pair. None of them starts a server."""

import json
import re
import socket
from collections.abc import Iterator
from typing import Any

import pytest

from bulwark_mindustry import client, envelope, framing, server
from bulwark_mindustry.client import BridgeClient

PLUGIN_SOURCE = server.PLUGIN_DIR / "src" / "main" / "java" / "bulwark" / "mindustry"


@pytest.fixture
def pair() -> Iterator[tuple[BridgeClient, socket.socket]]:
    ours, theirs = socket.socketpair()
    ours.settimeout(5)
    theirs.settimeout(5)
    with BridgeClient(ours) as bridge, theirs:
        yield bridge, theirs


def recv_exactly(sock: socket.socket, count: int) -> bytes:
    data = b""
    while len(data) < count:
        chunk = sock.recv(count - len(data))
        assert chunk, "the socket closed early"
        data += chunk
    return data


def read_request(sock: socket.socket) -> dict[str, object]:
    body = recv_exactly(sock, framing.decode_prefix(recv_exactly(sock, 4)))
    request = json.loads(body)
    assert isinstance(request, dict)
    return request


def send_reply(sock: socket.socket, reply: dict[str, object]) -> None:
    sock.sendall(framing.encode_frame(json.dumps(reply).encode()))


def test_ids_count_up_from_zero(pair: tuple[BridgeClient, socket.socket]) -> None:
    bridge, plugin = pair
    assert bridge.send_request("a") == 0
    assert bridge.send_request("b", {"n": 1}) == 1
    assert read_request(plugin) == {"jsonrpc": "2.0", "id": 0, "method": "a"}
    assert read_request(plugin) == {"jsonrpc": "2.0", "id": 1, "method": "b", "params": {"n": 1}}


def test_call_returns_the_result(pair: tuple[BridgeClient, socket.socket]) -> None:
    bridge, plugin = pair
    send_reply(plugin, {"jsonrpc": "2.0", "id": 0, "result": {"ok": True}})
    assert bridge.call("example") == {"ok": True}


def test_call_raises_remote_error_on_an_error_reply(
    pair: tuple[BridgeClient, socket.socket],
) -> None:
    bridge, plugin = pair
    send_reply(plugin, {"jsonrpc": "2.0", "id": 0, "error": {"code": -32601, "message": "No."}})
    with pytest.raises(client.RemoteError, match=r"No\. \(code -32601\)") as caught:
        bridge.call("missing")
    assert caught.value.code == envelope.METHOD_NOT_FOUND
    assert caught.value.message == "No."
    assert caught.value.request_id == 0


def test_call_refuses_a_reply_to_another_request(
    pair: tuple[BridgeClient, socket.socket],
) -> None:
    bridge, plugin = pair
    send_reply(plugin, {"jsonrpc": "2.0", "id": 5, "result": 1})
    with pytest.raises(envelope.ProtocolError, match="request 0, got one for 5"):
        bridge.call("example")


def test_hello_reads_both_versions(pair: tuple[BridgeClient, socket.socket]) -> None:
    bridge, plugin = pair
    result = {"protocol_version": 1, "mindustry_version": "160.8"}
    send_reply(plugin, {"jsonrpc": "2.0", "id": 0, "result": result})
    assert bridge.hello() == client.Hello(protocol_version=1, mindustry_version="160.8")
    assert read_request(plugin)["method"] == "hello"


@pytest.mark.parametrize(
    "result",
    [
        [],
        {"mindustry_version": "160.8"},
        {"protocol_version": True, "mindustry_version": "160.8"},
        {"protocol_version": 1},
        {"protocol_version": 1, "mindustry_version": 160},
    ],
)
def test_hello_refuses_a_bad_result(
    pair: tuple[BridgeClient, socket.socket], result: object
) -> None:
    bridge, plugin = pair
    send_reply(plugin, {"jsonrpc": "2.0", "id": 0, "result": result})
    with pytest.raises(envelope.ProtocolError, match="hello result"):
        bridge.hello()


def test_hello_refuses_another_protocol_version(pair: tuple[BridgeClient, socket.socket]) -> None:
    bridge, plugin = pair
    result = {"protocol_version": envelope.PROTOCOL_VERSION + 1, "mindustry_version": "160.8"}
    send_reply(plugin, {"jsonrpc": "2.0", "id": 0, "result": result})
    with pytest.raises(envelope.ProtocolError, match="speaks protocol version 2"):
        bridge.hello()


def test_step_sends_the_ticks_and_returns_the_tick(
    pair: tuple[BridgeClient, socket.socket],
) -> None:
    bridge, plugin = pair
    bridge.episode = 1
    send_reply(plugin, {"jsonrpc": "2.0", "id": 0, "result": step_result(240)})
    assert bridge.step(120) == client.StepReply(tick=240, game_over=False, winner=None)
    assert read_request(plugin) == {
        "jsonrpc": "2.0",
        "id": 0,
        "method": "step",
        "params": {"ticks": 120, "episode": 1},
    }


def step_result(tick: int, game_over: bool = False, winner: str | None = None) -> dict[str, Any]:
    """A step result in the protocol's member order."""
    return {"tick": tick, "game_over": game_over, "winner": winner}


def test_step_accepts_tick_zero(pair: tuple[BridgeClient, socket.socket]) -> None:
    bridge, plugin = pair
    bridge.episode = 1
    send_reply(plugin, {"jsonrpc": "2.0", "id": 0, "result": step_result(0)})
    assert bridge.step(1).tick == 0


def test_step_returns_a_game_over_and_its_winner(
    pair: tuple[BridgeClient, socket.socket],
) -> None:
    bridge, plugin = pair
    bridge.episode = 1
    send_reply(plugin, {"jsonrpc": "2.0", "id": 0, "result": step_result(130, True, "crux")})
    assert bridge.step(600) == client.StepReply(tick=130, game_over=True, winner="crux")


@pytest.mark.parametrize(
    "result",
    [
        [],
        None,
        {},
        {"tick": 0},
        {"tick": 0, "game_over": False},
        {"game_over": False, "tick": 0, "winner": None},
        {"tick": 0, "game_over": False, "winner": None, "extra": 1},
        step_result(True),
        step_result(False),
        step_result(-1),
        {"tick": 1.0, "game_over": False, "winner": None},
        {"tick": "120", "game_over": False, "winner": None},
        {"tick": None, "game_over": False, "winner": None},
        {"tick": 0, "game_over": None, "winner": None},
        {"tick": 0, "game_over": 0, "winner": None},
        {"tick": 0, "game_over": "true", "winner": "crux"},
        step_result(0, True, None),
        step_result(0, True, ""),
        {"tick": 0, "game_over": True, "winner": 3},
        step_result(0, False, "crux"),
        {"tick": 0, "game_over": False, "winner": ""},
    ],
)
def test_step_refuses_a_bad_result(
    pair: tuple[BridgeClient, socket.socket], result: object
) -> None:
    bridge, plugin = pair
    bridge.episode = 1
    send_reply(plugin, {"jsonrpc": "2.0", "id": 0, "result": result})
    with pytest.raises(envelope.ProtocolError, match="step result"):
        bridge.step(1)


def test_step_sends_an_explicit_episode_over_the_last_one_read(
    pair: tuple[BridgeClient, socket.socket],
) -> None:
    bridge, plugin = pair
    bridge.episode = 1
    send_reply(plugin, {"jsonrpc": "2.0", "id": 0, "result": step_result(5)})
    bridge.step(5, episode=7)
    assert read_request(plugin)["params"] == {"ticks": 5, "episode": 7}


def test_step_with_no_episode_read_raises_before_sending(
    pair: tuple[BridgeClient, socket.socket],
) -> None:
    bridge, plugin = pair
    with pytest.raises(ValueError, match="give an episode"):
        bridge.step(5)
    plugin.settimeout(0.2)
    with pytest.raises(TimeoutError):
        plugin.recv(1)


def test_step_raises_remote_error_on_a_refusal(pair: tuple[BridgeClient, socket.socket]) -> None:
    bridge, plugin = pair
    bridge.episode = 1
    error = {"code": -32602, "message": "ticks must be at least 1, got 0."}
    send_reply(plugin, {"jsonrpc": "2.0", "id": 0, "error": error})
    with pytest.raises(client.RemoteError, match="at least 1") as caught:
        bridge.step(0)
    assert caught.value.code == envelope.INVALID_PARAMS


def test_read_reply_reports_a_closed_connection(pair: tuple[BridgeClient, socket.socket]) -> None:
    bridge, plugin = pair
    plugin.close()
    with pytest.raises(client.ConnectionClosedError):
        bridge.read_reply()


def test_read_reply_reports_a_stream_that_ends_inside_a_reply(
    pair: tuple[BridgeClient, socket.socket],
) -> None:
    bridge, plugin = pair
    plugin.sendall(b"\x00\x00")
    plugin.close()
    with pytest.raises(framing.StreamEndedError, match="length prefix"):
        bridge.read_reply()


def test_read_reply_reads_a_body_split_across_sends(
    pair: tuple[BridgeClient, socket.socket],
) -> None:
    bridge, plugin = pair
    frame = framing.encode_frame(b'{"jsonrpc":"2.0","id":0,"result":1}')
    plugin.sendall(frame[:3])
    plugin.sendall(frame[3:10])
    plugin.sendall(frame[10:])
    assert bridge.read_reply() == envelope.Reply(id=0, result=1)


def java_constant(file: str, name: str) -> str:
    source = (PLUGIN_SOURCE / file).read_text(encoding="utf-8")
    match = re.search(rf"\b{name}\s*=\s*([^;]+);", source)
    assert match is not None, f"{file} has no {name}"
    return match.group(1).strip()


def test_the_plugin_and_adapter_agree_on_the_constants() -> None:
    assert java_constant("Protocol.java", "VERSION") == str(envelope.PROTOCOL_VERSION)
    assert java_constant("Protocol.java", "MAX_BODY_BYTES") == "16 * 1024 * 1024"
    assert framing.MAX_BODY_BYTES == 16 * 1024 * 1024
    assert java_constant("Protocol.java", "MIN_BODY_BYTES") == str(framing.MIN_BODY_BYTES)
    assert java_constant("BulwarkPlugin.java", "DEFAULT_PORT") == str(client.DEFAULT_PORT)
    assert java_constant("BulwarkPlugin.java", "PORT_VARIABLE") == f'"{client.PORT_VARIABLE}"'
    assert java_constant("BulwarkPlugin.java", "LISTENING_LINE") == f'"{client.LISTENING_LINE}"'
    assert java_constant("Clock.java", "MAX_STEP_TICKS") == f"{client.MAX_STEP_TICKS:_}"
    assert java_constant("Clock.java", "NO_GAME") == str(client.NO_GAME)
    assert java_constant("Clock.java", "MAP_ENDED") == str(client.MAP_ENDED)
    assert java_constant("Observation.java", "COMING_WAVES") == str(client.COMING_WAVES)
