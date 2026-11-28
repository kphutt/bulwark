"""Unit tests for the frame encoding: prefix width, byte order, signedness and size limits."""

import io
import struct

import pytest

from bulwark_mindustry import framing
from bulwark_mindustry.framing import MAX_BODY_BYTES


def reader(data: bytes) -> framing.ReadExactly:
    return io.BytesIO(data).read


def test_the_protocol_example_frame() -> None:
    # The worked example in protocol.md: the body {} is the frame 00 00 00 02 7b 7d.
    assert framing.encode_frame(b"{}") == bytes.fromhex("00 00 00 02 7b 7d")


def test_the_prefix_is_four_bytes_big_endian() -> None:
    frame = framing.encode_frame(b"x" * 0x010203)
    assert frame[:4] == bytes([0x00, 0x01, 0x02, 0x03])
    assert len(frame) == 4 + 0x010203


def test_the_prefix_is_signed() -> None:
    # A prefix with its top bit set reads as negative, as Java's readInt reads it, and is refused.
    assert framing.PREFIX.unpack(b"\x80\x00\x00\x01") == (-(2**31) + 1,)
    with pytest.raises(framing.FramingError, match="-2147483647 bytes"):
        framing.decode_prefix(b"\x80\x00\x00\x01")
    with pytest.raises(framing.FramingError, match="-1 bytes"):
        framing.decode_prefix(b"\xff\xff\xff\xff")


def test_the_limits_are_one_byte_and_sixteen_mib() -> None:
    assert framing.MIN_BODY_BYTES == 1
    assert MAX_BODY_BYTES == 16_777_216


def test_decode_prefix_accepts_the_limits() -> None:
    assert framing.decode_prefix(b"\x00\x00\x00\x01") == 1
    assert framing.decode_prefix(struct.pack(">i", MAX_BODY_BYTES)) == MAX_BODY_BYTES


@pytest.mark.parametrize("size", [0, MAX_BODY_BYTES + 1, 2**31 - 1])
def test_decode_prefix_refuses_a_size_out_of_range(size: int) -> None:
    with pytest.raises(framing.FramingError, match=f"{size} bytes"):
        framing.decode_prefix(struct.pack(">i", size))


@pytest.mark.parametrize("prefix", [b"", b"\x00\x00\x01", b"\x00\x00\x00\x01\x00"])
def test_decode_prefix_needs_exactly_four_bytes(prefix: bytes) -> None:
    with pytest.raises(ValueError, match="4 bytes"):
        framing.decode_prefix(prefix)


def test_a_body_at_the_size_limit_round_trips() -> None:
    body = bytes(range(256)) * (MAX_BODY_BYTES // 256)
    assert len(body) == MAX_BODY_BYTES
    frame = framing.encode_frame(body)
    assert frame[:4] == b"\x01\x00\x00\x00"
    assert framing.read_frame(reader(frame)) == body


def test_a_body_over_the_size_limit_is_refused() -> None:
    with pytest.raises(framing.FramingError, match=f"{MAX_BODY_BYTES + 1} bytes"):
        framing.encode_frame(b"x" * (MAX_BODY_BYTES + 1))


def test_an_empty_body_is_refused() -> None:
    with pytest.raises(framing.FramingError, match="0 bytes"):
        framing.encode_frame(b"")


def test_a_one_byte_body_round_trips() -> None:
    assert framing.read_frame(reader(framing.encode_frame(b"7"))) == b"7"


def test_read_frame_reads_frames_back_to_back() -> None:
    read = reader(framing.encode_frame(b"one") + framing.encode_frame(b"two"))
    assert framing.read_frame(read) == b"one"
    assert framing.read_frame(read) == b"two"
    assert framing.read_frame(read) is None


def test_read_frame_returns_none_at_a_clean_end() -> None:
    assert framing.read_frame(reader(b"")) is None


def test_read_frame_refuses_a_bad_prefix_before_reading_the_body() -> None:
    stream = io.BytesIO(struct.pack(">i", MAX_BODY_BYTES + 1) + b"rest")
    with pytest.raises(framing.FramingError):
        framing.read_frame(stream.read)
    assert stream.read() == b"rest"


@pytest.mark.parametrize("partial", [b"\x00", b"\x00\x00", b"\x00\x00\x00"])
def test_read_frame_reports_a_stream_that_ends_inside_the_prefix(partial: bytes) -> None:
    with pytest.raises(framing.StreamEndedError, match="length prefix"):
        framing.read_frame(reader(partial))


def test_read_frame_reports_a_stream_that_ends_inside_the_body() -> None:
    with pytest.raises(framing.StreamEndedError, match="2 of 3 bytes"):
        framing.read_frame(reader(b"\x00\x00\x00\x03ab"))
