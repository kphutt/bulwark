"""A client for the bridge socket that the bulwark plugin serves on the loopback address.

    with BridgeClient.connect(port) as client:
        hello = client.hello()

The client frames and checks messages as games/mindustry/protocol.md sets them. It may send
several requests before it reads their replies, and the replies come back in request order.
"""

from __future__ import annotations

import socket
from collections.abc import Mapping
from dataclasses import dataclass
from types import TracebackType
from typing import Any, Self

from bulwark_mindustry import envelope, framing

DEFAULT_HOST = "127.0.0.1"
"""The plugin listens on the IPv4 loopback address only."""

DEFAULT_PORT = 6870
"""The plugin's port when BULWARK_BRIDGE_PORT is not set. BulwarkPlugin.DEFAULT_PORT must match."""

PORT_VARIABLE = "BULWARK_BRIDGE_PORT"
"""The environment variable that sets the plugin's port. 0 lets the OS pick a free one."""

LISTENING_LINE = "bulwark bridge listening on "
"""The start of the line the plugin logs once it listens. BulwarkPlugin.LISTENING_LINE matches."""

MAX_STEP_TICKS = 1_000_000
"""The most ticks one step may run. Clock.MAX_STEP_TICKS must match."""

NO_GAME = -32000
"""The error code for a step sent with no map loaded. Clock.NO_GAME must match."""

MAP_ENDED = -32001
"""The error code for a step whose map ended before its ticks ran. Clock.MAP_ENDED must match."""

DEFAULT_TIMEOUT_SECONDS = 10.0
_RECV_CHUNK_BYTES = 1 << 20


class ConnectionClosedError(Exception):
    """The plugin closed the connection where a reply should have been."""


class RemoteError(Exception):
    """The plugin answered a request with an error reply."""

    def __init__(self, request_id: int | None, error: envelope.ErrorObject) -> None:
        super().__init__(f"{error.message} (code {error.code})")
        self.request_id = request_id
        self.code = error.code
        self.data = error.data


@dataclass(frozen=True)
class Hello:
    """The hello reply: the protocol version the plugin speaks, and the Mindustry version."""

    protocol_version: int
    mindustry_version: str


class BridgeClient:
    """One connection to the plugin. Ids count up from 0 and are never reused on it."""

    def __init__(self, sock: socket.socket) -> None:
        self._sock = sock
        self._next_id = 0

    @classmethod
    def connect(
        cls,
        port: int = DEFAULT_PORT,
        host: str = DEFAULT_HOST,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> Self:
        """Connect to the plugin. The timeout covers the connect and every later read."""
        sock = socket.create_connection((host, port), timeout=timeout)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        return cls(sock)

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        self._sock.close()

    def send_request(self, method: str, params: Mapping[str, Any] | None = None) -> int:
        """Send a request without waiting for its reply, and return the id it was sent with."""
        request_id = self._next_id
        body = envelope.encode_request(request_id, method, params)
        self._next_id += 1
        self.send_body(body)
        return request_id

    def send_body(self, body: bytes) -> None:
        """Frame a body as it is and send it. Tests use it to send bodies that break the rules."""
        self._sock.sendall(framing.encode_frame(body))

    def send_raw(self, data: bytes) -> None:
        """Send bytes with no framing at all. Tests use it to send a bad prefix."""
        self._sock.sendall(data)

    def read_reply(self) -> envelope.Reply:
        """Wait for the next reply, and check it against the envelope."""
        body = framing.read_frame(self._read_exactly)
        if body is None:
            raise ConnectionClosedError("the plugin closed the connection")
        return envelope.decode_reply(body)

    def call(self, method: str, params: Mapping[str, Any] | None = None) -> Any:
        """Send a request, wait for its reply and return its result.

        Use it only when no earlier request is still waiting for its reply. An error reply raises
        RemoteError.
        """
        request_id = self.send_request(method, params)
        reply = self.read_reply()
        if reply.id != request_id:
            raise envelope.ProtocolError(
                f"expected the reply to request {request_id}, got one for {reply.id}"
            )
        if reply.error is not None:
            raise RemoteError(reply.id, reply.error)
        return reply.result

    def hello(self) -> Hello:
        """Ask the plugin for its protocol version and its Mindustry version.

        Raises ProtocolError if the plugin speaks another protocol version than the adapter, so
        no caller can forget to check.
        """
        result = self.call("hello")
        if not isinstance(result, dict):
            raise envelope.ProtocolError(f"the hello result must be an object, got {result!r}")
        protocol_version = result.get("protocol_version")
        mindustry_version = result.get("mindustry_version")
        if isinstance(protocol_version, bool) or not isinstance(protocol_version, int):
            raise envelope.ProtocolError("the hello result's protocol_version must be an integer")
        if not isinstance(mindustry_version, str):
            raise envelope.ProtocolError("the hello result's mindustry_version must be a string")
        if protocol_version != envelope.PROTOCOL_VERSION:
            raise envelope.ProtocolError(
                f"the plugin speaks protocol version {protocol_version}, "
                f"but the adapter speaks version {envelope.PROTOCOL_VERSION}"
            )
        return Hello(protocol_version=protocol_version, mindustry_version=mindustry_version)

    def step(self, ticks: int) -> int:
        """Run exactly `ticks` game ticks, each 1/60 s of game time, and return the game's tick.

        The game is paused before and after. The tick is the map's game time, in whole ticks. The
        plugin refuses a count below 1 or above MAX_STEP_TICKS, which raises RemoteError. A long
        step can take longer than the read timeout passed to connect.
        """
        return parse_step_result(self.call("step", {"ticks": ticks}))

    def _read_exactly(self, count: int) -> bytes:
        chunks: list[bytes] = []
        remaining = count
        while remaining > 0:
            chunk = self._sock.recv(min(remaining, _RECV_CHUNK_BYTES))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        return b"".join(chunks)


def parse_step_result(result: Any) -> int:
    """Return the tick from a step result, or raise ProtocolError if the result is malformed."""
    if not isinstance(result, dict):
        raise envelope.ProtocolError(f"the step result must be an object, got {result!r}")
    tick = result.get("tick")
    if isinstance(tick, bool) or not isinstance(tick, int) or tick < 0:
        raise envelope.ProtocolError(
            f"the step result's tick must be a whole number of ticks, got {tick!r}"
        )
    return tick
