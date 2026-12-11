"""Unit tests for the JSON-RPC envelope: requests the adapter writes, and replies it reads."""

import json
from typing import Any

import pytest

from bulwark_mindustry import envelope
from bulwark_mindustry.envelope import ErrorObject, ProtocolError, Reply


def test_encode_request_without_params() -> None:
    body = envelope.encode_request(0, "hello")
    assert json.loads(body) == {"jsonrpc": "2.0", "id": 0, "method": "hello"}


def test_encode_request_with_params() -> None:
    body = envelope.encode_request(7, "example", {"count": 3})
    assert json.loads(body) == {
        "jsonrpc": "2.0",
        "id": 7,
        "method": "example",
        "params": {"count": 3},
    }


def test_encode_request_keeps_empty_params() -> None:
    assert json.loads(envelope.encode_request(0, "hello", {}))["params"] == {}


def test_encode_request_writes_utf8_not_escapes() -> None:
    body = envelope.encode_request(1, "example", {"name": "café"})
    assert "café".encode() in body


def test_encode_request_accepts_the_largest_id() -> None:
    assert json.loads(envelope.encode_request(2**31 - 1, "hello"))["id"] == 2**31 - 1


@pytest.mark.parametrize("request_id", [-1, 2**31, True, 1.0, "1"])
def test_encode_request_refuses_a_bad_id(request_id: Any) -> None:
    with pytest.raises(ProtocolError, match="id"):
        envelope.encode_request(request_id, "hello")


def test_encode_request_refuses_a_non_string_method() -> None:
    with pytest.raises(ProtocolError, match="method"):
        envelope.encode_request(0, 5)  # type: ignore[arg-type]


def test_encode_request_refuses_params_that_are_not_a_mapping() -> None:
    with pytest.raises(ProtocolError, match="params"):
        envelope.encode_request(0, "hello", [1, 2])  # type: ignore[arg-type]


def test_encode_request_refuses_nan() -> None:
    with pytest.raises(ValueError, match="JSON compliant"):
        envelope.encode_request(0, "example", {"x": float("nan")})


def test_decode_a_result_reply() -> None:
    reply = envelope.decode_reply(b'{"jsonrpc": "2.0", "id": 7, "result": {"done": true}}')
    assert reply == Reply(id=7, result={"done": True})


def test_decode_a_null_result() -> None:
    assert envelope.decode_reply(b'{"jsonrpc":"2.0","id":0,"result":null}') == Reply(id=0)


def test_decode_an_error_reply() -> None:
    body = (
        b'{"jsonrpc": "2.0", "id": 8, "error": '
        b'{"code": -32602, "message": "count must be at least 1, got -1."}}'
    )
    reply = envelope.decode_reply(body)
    assert reply.id == 8
    assert reply.result is None
    assert reply.error == ErrorObject(code=-32602, message="count must be at least 1, got -1.")


def test_decode_an_error_reply_with_a_null_id_and_data() -> None:
    body = b'{"jsonrpc":"2.0","id":null,"error":{"code":-32700,"message":"m","data":[1]}}'
    reply = envelope.decode_reply(body)
    assert reply == Reply(id=None, error=ErrorObject(code=-32700, message="m", data=[1]))


def test_the_error_codes_are_the_json_rpc_ones() -> None:
    assert envelope.PARSE_ERROR == -32700
    assert envelope.INVALID_REQUEST == -32600
    assert envelope.METHOD_NOT_FOUND == -32601
    assert envelope.INVALID_PARAMS == -32602
    assert envelope.INTERNAL_ERROR == -32603


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        (b"\xff", "UTF-8"),
        (b"{", "JSON"),
        ('﻿{"jsonrpc":"2.0","id":0,"result":1}'.encode(), "JSON"),
        (b'{"jsonrpc":"2.0","id":0,"result":NaN}', "the reply holds NaN, which is not valid JSON"),
        (b'{"jsonrpc":"2.0","id":0,"id":1,"result":1}', "the reply repeats the member name 'id'"),
        (b"[]", "object"),
        (b'{"jsonrpc":"2.0","id":0,"result":1,"extra":1}', "unknown members: extra"),
        (b'{"jsonrpc":"1.0","id":0,"result":1}', "jsonrpc"),
        (b'{"id":0,"result":1}', "jsonrpc"),
        (b'{"jsonrpc":"2.0","result":1}', "no id"),
        (b'{"jsonrpc":"2.0","id":"0","result":1}', "id"),
        (b'{"jsonrpc":"2.0","id":true,"result":1}', "id"),
        (b'{"jsonrpc":"2.0","id":-1,"result":1}', "id"),
        (b'{"jsonrpc":"2.0","id":2147483648,"result":1}', "id"),
        (b'{"jsonrpc":"2.0","id":0}', "exactly one"),
        (b'{"jsonrpc":"2.0","id":0,"result":1,"error":{"code":1,"message":"m"}}', "exactly one"),
        (b'{"jsonrpc":"2.0","id":0,"error":"bad"}', "must be an object"),
        (b'{"jsonrpc":"2.0","id":0,"error":{"code":1,"message":"m","x":1}}', "unknown members: x"),
        (b'{"jsonrpc":"2.0","id":0,"error":{"message":"m"}}', "code"),
        (b'{"jsonrpc":"2.0","id":0,"error":{"code":false,"message":"m"}}', "code"),
        (b'{"jsonrpc":"2.0","id":0,"error":{"code":1.5,"message":"m"}}', "code"),
        (b'{"jsonrpc":"2.0","id":0,"error":{"code":1}}', "message"),
        (b'{"jsonrpc":"2.0","id":0,"error":{"code":1,"message":2}}', "message"),
    ],
)
def test_decode_reply_refuses_a_reply_that_breaks_the_envelope(body: bytes, reason: str) -> None:
    with pytest.raises(ProtocolError, match=reason):
        envelope.decode_reply(body)


def test_decode_reply_refuses_nesting_too_deep_to_read() -> None:
    body = b'{"jsonrpc":"2.0","id":0,"result":' + b"[" * 100_000 + b"]" * 100_000 + b"}"
    with pytest.raises(ProtocolError, match="too deep"):
        envelope.decode_reply(body)


def test_decode_reply_refuses_an_integer_too_long_to_convert() -> None:
    body = b'{"jsonrpc":"2.0","id":0,"result":' + b"1" * 5000 + b"}"
    with pytest.raises(ProtocolError, match="not valid JSON"):
        envelope.decode_reply(body)


def test_decode_reply_accepts_the_largest_id() -> None:
    assert envelope.decode_reply(b'{"jsonrpc":"2.0","id":2147483647,"result":1}').id == 2**31 - 1


@pytest.mark.parametrize("number", ["1e400", "-1e400", "1.5e309"])
def test_decode_json_refuses_a_number_too_large_for_a_float(number: str) -> None:
    # Python's float() reads each of these as infinity, though each is valid JSON.
    with pytest.raises(ProtocolError, match=rf"^x holds {number}, which is too large for a float$"):
        envelope.decode_json(f'{{"a":{number}}}'.encode(), "x")


def test_decode_json_keeps_every_finite_float() -> None:
    assert envelope.decode_json(b'{"a":1e308,"b":-0.5,"c":5e-324,"d":2}', "x") == {
        "a": 1e308,
        "b": -0.5,
        "c": 5e-324,
        "d": 2,
    }


def test_decode_json_refuses_an_integer_too_large_for_a_float() -> None:
    # float() raises OverflowError on 401 digits. The parser's own limit is 4,300 digits.
    big = "1" * 401
    with pytest.raises(ProtocolError, match=rf"^x holds {big}, which is too large for a float$"):
        envelope.decode_json(f'{{"a":{big}}}'.encode(), "x")
    with pytest.raises(ProtocolError, match="too large for a float"):
        envelope.decode_json(f'{{"a":-{big}}}'.encode(), "x")


def test_decode_json_keeps_the_largest_integer_a_float_holds() -> None:
    largest = int(1.7976931348623157e308)
    assert envelope.decode_json(f"[{largest},{-largest},0]".encode(), "x") == [largest, -largest, 0]
    with pytest.raises(ProtocolError, match="too large for a float"):
        envelope.decode_json(f"[{largest * 2}]".encode(), "x")
    # float() rounds 2**1024 - 2**970 up to infinity, and the integer below it down to `largest`.
    edge = 2**1024 - 2**970
    assert envelope.decode_json(f"[{edge - 1}]".encode(), "x") == [edge - 1]
    with pytest.raises(ProtocolError, match="too large for a float"):
        envelope.decode_json(f"[{edge}]".encode(), "x")
