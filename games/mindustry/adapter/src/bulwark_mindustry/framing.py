"""Frames on the bridge socket, as games/mindustry/protocol.md sets them.

A frame is a 4-byte length prefix, then a body of exactly that many bytes. The prefix is a
big-endian, signed 32-bit integer that counts the body only. A body is 1 byte to 16 MiB.

This module only turns bodies into frames and back. It knows nothing about sockets or JSON, so its
tests need neither.
"""

from __future__ import annotations

import struct
from collections.abc import Callable

PREFIX = struct.Struct(">i")
"""The length prefix: big-endian, signed, 32 bits. Java's DataInputStream.readInt reads the same."""

MIN_BODY_BYTES = 1
MAX_BODY_BYTES = 16 * 1024 * 1024
"""16 MiB, which is 16,777,216 bytes. The plugin's Protocol.MAX_BODY_BYTES must match it."""

ReadExactly = Callable[[int], bytes]
"""Reads n bytes from a stream. It returns fewer only when the stream ends first."""


class FramingError(Exception):
    """A prefix is out of range. The stream can no longer be trusted, so the connection ends."""


class StreamEndedError(Exception):
    """The stream ended part way through a frame. Neither end retries a partial frame."""


def check_body_size(size: int) -> None:
    """Raise FramingError unless a body of this many bytes is allowed."""
    if not MIN_BODY_BYTES <= size <= MAX_BODY_BYTES:
        raise FramingError(
            f"a body of {size} bytes is outside the range {MIN_BODY_BYTES} to {MAX_BODY_BYTES}"
        )


def encode_frame(body: bytes) -> bytes:
    """Return the frame for a body: its length prefix, then the body."""
    check_body_size(len(body))
    return PREFIX.pack(len(body)) + body


def decode_prefix(prefix: bytes) -> int:
    """Return the body size a 4-byte prefix gives, or raise FramingError if it is out of range."""
    if len(prefix) != PREFIX.size:
        raise ValueError(f"a length prefix is {PREFIX.size} bytes, got {len(prefix)}")
    (size,) = PREFIX.unpack(prefix)
    check_body_size(size)
    return int(size)


def read_frame(read_exactly: ReadExactly) -> bytes | None:
    """Read one frame and return its body, or None if the stream ended cleanly before it began.

    A prefix out of range raises FramingError before any of the body is read. A stream that ends
    part way through the prefix or the body raises StreamEndedError.
    """
    prefix = read_exactly(PREFIX.size)
    if not prefix:
        return None
    if len(prefix) < PREFIX.size:
        raise StreamEndedError("the stream ended part way through a length prefix")
    size = decode_prefix(prefix)
    body = read_exactly(size)
    if len(body) < size:
        raise StreamEndedError(
            f"the stream ended part way through a body: {len(body)} of {size} bytes came"
        )
    return body
