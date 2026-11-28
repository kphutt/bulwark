"""Integration tests: the adapter's client against the real plugin on a real Mindustry server.

They are marked `integration`, so a plain pytest run and the hooks leave them out. See conftest.py
for the command that runs them.
"""

from __future__ import annotations

import contextlib
import json
import socket
import struct
import threading

import pytest

from bulwark_mindustry import client, envelope, framing, server
from bulwark_mindustry.client import BridgeClient
from bulwark_mindustry.envelope import Reply

from .conftest import RunningServer

pytestmark = pytest.mark.integration


def hello_body(request_id: int) -> bytes:
    return envelope.encode_request(request_id, "hello")


def assert_hello(reply: Reply, request_id: int) -> None:
    assert reply.id == request_id
    assert reply.error is None
    assert reply.result == {
        "protocol_version": envelope.PROTOCOL_VERSION,
        "mindustry_version": server.MINDUSTRY_VERSION.removeprefix("v"),
    }


def assert_error(reply: Reply, request_id: int | None, code: int) -> None:
    assert reply.id == request_id
    assert reply.error is not None, reply
    assert reply.error.code == code, reply.error
    assert reply.error.message


def assert_closed(bridge: BridgeClient) -> None:
    with pytest.raises((client.ConnectionClosedError, ConnectionResetError)):
        bridge.read_reply()


def test_hello_returns_both_versions(bridge: BridgeClient) -> None:
    hello = bridge.hello()
    assert hello.protocol_version == envelope.PROTOCOL_VERSION
    assert hello.mindustry_version == server.MINDUSTRY_VERSION.removeprefix("v")


def test_the_bridge_listens_on_loopback(mindustry_server: RunningServer) -> None:
    assert mindustry_server.host == "127.0.0.1"


def _non_loopback_address() -> str | None:
    """This machine's address on its default route, or None if it has none."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            # Connecting a UDP socket only picks a route. It sends nothing.
            probe.connect(("192.0.2.1", 9))
        except OSError:
            return None
        address: str = probe.getsockname()[0]
    return None if address.startswith("127.") or address == "0.0.0.0" else address  # noqa: S104


def test_the_plugin_accepts_no_connection_on_a_non_loopback_address(
    mindustry_server: RunningServer,
) -> None:
    address = _non_loopback_address()
    if address is None:
        pytest.skip("this machine has no non-loopback IPv4 address to try")
    # Refused or timed out: either way, the plugin did not accept it.
    with pytest.raises(OSError):
        socket.create_connection((address, mindustry_server.port), timeout=3).close()
    # The loopback address still works on the same port.
    with BridgeClient.connect(mindustry_server.port) as bridge:
        assert bridge.hello().protocol_version == envelope.PROTOCOL_VERSION


@pytest.mark.parametrize(
    "bad_body",
    [
        b"{not json",
        b"\xff\xfe",
        b"\xef\xbb\xbf{}",
        b'{"jsonrpc":"2.0","id":0,"method":"hello",}',
        b"{'jsonrpc':'2.0'}",
        b"NaN",
        b"01",
        b"[1,]",
        b'"tab\there"',
        b'"\\x"',
        b'"\\u12g4"',
        b"{} {}",
        b"/* comment */ {}",
        b'{"id":0,"id":1}',
        b"[" * 600 + b"]" * 600,
    ],
)
def test_a_malformed_body_between_two_requests_gets_its_reply_in_order(
    bridge: BridgeClient, bad_body: bytes
) -> None:
    bridge.send_request("hello")
    bridge.send_body(bad_body)
    bridge.send_request("hello")
    assert_hello(bridge.read_reply(), 0)
    assert_error(bridge.read_reply(), None, envelope.PARSE_ERROR)
    assert_hello(bridge.read_reply(), 1)


@pytest.mark.parametrize(
    ("body", "reply_id"),
    [
        (b"[]", None),
        (b"[{}]", None),
        (b"7", None),
        (b"null", None),
        (b'{"jsonrpc":"2.0","method":"hello"}', None),
        (b'{"jsonrpc":"2.0","id":"1","method":"hello"}', None),
        (b'{"jsonrpc":"2.0","id":-1,"method":"hello"}', None),
        (b'{"jsonrpc":"2.0","id":1.0,"method":"hello"}', None),
        (b'{"jsonrpc":"2.0","id":2147483648,"method":"hello"}', None),
        (b'{"jsonrpc":"2.0","id":5,"method":"hello","extra":1}', 5),
        (b'{"jsonrpc":"1.0","id":5,"method":"hello"}', 5),
        (b'{"id":5,"method":"hello"}', 5),
        (b'{"jsonrpc":"2.0","id":5}', 5),
        (b'{"jsonrpc":"2.0","id":5,"method":7}', 5),
        (b'{"jsonrpc":"2.0","id":5,"method":"hello","params":[]}', 5),
        (b'{"jsonrpc":"2.0","id":5,"method":"hello","params":null}', 5),
    ],
)
def test_an_invalid_request_gets_an_invalid_request_reply(
    bridge: BridgeClient, body: bytes, reply_id: int | None
) -> None:
    bridge.send_body(body)
    bridge.send_body(hello_body(9))
    assert_error(bridge.read_reply(), reply_id, envelope.INVALID_REQUEST)
    assert_hello(bridge.read_reply(), 9)


def test_the_largest_id_is_accepted(bridge: BridgeClient) -> None:
    bridge.send_body(hello_body(envelope.MAX_ID))
    assert_hello(bridge.read_reply(), envelope.MAX_ID)


def test_an_unknown_method_gets_method_not_found(bridge: BridgeClient) -> None:
    with pytest.raises(client.RemoteError) as caught:
        bridge.call("no_such_message")
    assert caught.value.code == envelope.METHOD_NOT_FOUND
    assert caught.value.request_id == 0


def test_an_error_message_repeats_only_the_start_of_a_long_name(bridge: BridgeClient) -> None:
    long_name = "m" * (framing.MAX_BODY_BYTES - 100)
    with pytest.raises(client.RemoteError) as caught:
        bridge.call(long_name)
    assert caught.value.code == envelope.METHOD_NOT_FOUND
    assert len(str(caught.value)) < 200


def test_hello_refuses_params(bridge: BridgeClient) -> None:
    with pytest.raises(client.RemoteError) as caught:
        bridge.call("hello", {"x": 1})
    assert caught.value.code == envelope.INVALID_PARAMS
    # An empty params object is the same as none.
    assert bridge.call("hello", {})["protocol_version"] == envelope.PROTOCOL_VERSION


def test_many_pipelined_requests_come_back_in_order(bridge: BridgeClient) -> None:
    ids = [bridge.send_request("hello") for _ in range(200)]
    for request_id in ids:
        assert_hello(bridge.read_reply(), request_id)


def test_a_body_at_the_size_limit_is_read_in_full(bridge: BridgeClient) -> None:
    # A hello whose params pad the body to exactly the largest size. hello refuses the params,
    # which proves the plugin read the whole body and parsed it.
    shell = json.dumps({"jsonrpc": "2.0", "id": 0, "method": "hello", "params": {"pad": ""}})
    pad = "x" * (framing.MAX_BODY_BYTES - len(shell))
    body = shell.replace('"pad": ""', f'"pad": "{pad}"').encode()
    assert len(body) == framing.MAX_BODY_BYTES
    bridge.send_body(body)
    bridge.send_body(hello_body(1))
    assert_error(bridge.read_reply(), 0, envelope.INVALID_PARAMS)
    assert_hello(bridge.read_reply(), 1)


@pytest.mark.parametrize("size", [0, -1, framing.MAX_BODY_BYTES + 1, -(2**31)])
def test_a_bad_prefix_gets_earlier_replies_then_an_error_then_a_close(
    bridge: BridgeClient, size: int
) -> None:
    bridge.send_body(hello_body(0))
    bridge.send_body(hello_body(1))
    bridge.send_raw(struct.pack(">i", size) + b"anything after it is never read")
    assert_hello(bridge.read_reply(), 0)
    assert_hello(bridge.read_reply(), 1)
    assert_error(bridge.read_reply(), None, envelope.INVALID_REQUEST)
    assert_closed(bridge)


def test_earlier_replies_survive_a_bad_prefix_with_much_unread_data_after_it(
    bridge: BridgeClient,
) -> None:
    # The plugin stops reading at the bad prefix, so most of these bytes are never read. Closing a
    # socket with unread input can reset the connection and drop replies not yet delivered.
    bridge.send_body(hello_body(0))
    bridge.send_body(hello_body(1))

    def send_the_rest() -> None:
        # The plugin may close before every byte has gone out, which breaks the send. That is
        # allowed. What matters is that the replies below still arrive.
        with contextlib.suppress(BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            bridge.send_raw(struct.pack(">i", 0) + b"x" * (4 * 1024 * 1024))

    # Send from a thread, so the replies are read while the send is still going.
    sender = threading.Thread(target=send_the_rest, name="unread-data-sender")
    sender.start()
    try:
        assert_hello(bridge.read_reply(), 0)
        assert_hello(bridge.read_reply(), 1)
        assert_error(bridge.read_reply(), None, envelope.INVALID_REQUEST)
        assert_closed(bridge)
    finally:
        sender.join(timeout=30)
    assert not sender.is_alive()


def test_a_partial_frame_then_a_close_leaves_the_bridge_working(
    mindustry_server: RunningServer,
) -> None:
    with BridgeClient.connect(mindustry_server.port) as first:
        first.send_raw(b"\x00\x00\x00\x10only part")
    with BridgeClient.connect(mindustry_server.port) as second:
        assert second.hello().protocol_version == envelope.PROTOCOL_VERSION


def test_replies_still_come_after_the_client_ends_its_stream(bridge: BridgeClient) -> None:
    bridge.send_body(hello_body(0))
    bridge.send_body(hello_body(1))
    bridge._sock.shutdown(socket.SHUT_WR)
    assert_hello(bridge.read_reply(), 0)
    assert_hello(bridge.read_reply(), 1)
    assert_closed(bridge)


def test_two_connections_each_get_their_own_replies(mindustry_server: RunningServer) -> None:
    with (
        BridgeClient.connect(mindustry_server.port) as first,
        BridgeClient.connect(mindustry_server.port) as second,
    ):
        first.send_request("hello")
        second.send_request("no_such_message")
        first.send_request("hello")
        assert_error(second.read_reply(), 0, envelope.METHOD_NOT_FOUND)
        assert_hello(first.read_reply(), 0)
        assert_hello(first.read_reply(), 1)
