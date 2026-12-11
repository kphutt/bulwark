"""The JSON-RPC 2.0 envelope every body carries, as games/mindustry/protocol.md sets it.

The adapter writes requests and reads replies. It checks every reply against the envelope, so a
plugin bug shows up as a ProtocolError here, not as a strange value deep in the run loop.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

PROTOCOL_VERSION = 1
"""The protocol version the adapter speaks. The plugin's Protocol.VERSION must match it."""

JSONRPC = "2.0"
MAX_ID = 2**31 - 1
"""The largest request id, so an id fits a Java int."""

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603

_REPLY_MEMBERS = frozenset({"jsonrpc", "id", "result", "error"})
_ERROR_MEMBERS = frozenset({"code", "message", "data"})


class ProtocolError(Exception):
    """A reply that breaks the protocol, or a request the adapter refuses to send."""


@dataclass(frozen=True)
class ErrorObject:
    """The error object of an error reply."""

    code: int
    message: str
    data: Any = None


@dataclass(frozen=True)
class Reply:
    """One reply. Exactly one of result and error is set, unless the result is JSON null."""

    id: int | None
    result: Any = None
    error: ErrorObject | None = None


def encode_request(request_id: int, method: str, params: Mapping[str, Any] | None = None) -> bytes:
    """Return a request body as UTF-8 JSON. Leave params out for a message that takes none."""
    if isinstance(request_id, bool) or not isinstance(request_id, int):
        raise ProtocolError(f"a request id must be an integer, got {request_id!r}")
    if not 0 <= request_id <= MAX_ID:
        raise ProtocolError(f"a request id must be from 0 to {MAX_ID}, got {request_id}")
    if not isinstance(method, str):
        raise ProtocolError(f"a method must be a string, got {method!r}")
    message: dict[str, Any] = {"jsonrpc": JSONRPC, "id": request_id, "method": method}
    if params is not None:
        if not isinstance(params, Mapping):
            raise ProtocolError(f"params must be a mapping, got {type(params).__name__}")
        message["params"] = dict(params)
    return json.dumps(message, ensure_ascii=False, allow_nan=False).encode("utf-8")


def decode_json(body: bytes, what: str) -> Any:
    """Read UTF-8 JSON strictly, or raise ProtocolError, naming `what` was read.

    It refuses what Python's own parser lets through: a repeated member name, which it would
    read as the last value; NaN, Infinity and -Infinity, which are not JSON; and a number too
    large for a float, such as 1e400, which it would read as infinity, or an integer larger than
    any float, which float() cannot convert. Every reply and
    observation the pack reads goes through it, so a stored observation reads the way a live
    reply does.
    """
    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError as error:
        raise ProtocolError(f"{what} is not valid UTF-8: {error}") from None

    def no_duplicate_members(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for name, value in pairs:
            if name in result:
                raise ProtocolError(f"{what} repeats the member name {name!r}")
            result[name] = value
        return result

    def no_constants(name: str) -> Any:
        raise ProtocolError(f"{what} holds {name}, which is not valid JSON")

    def finite_float(number: str) -> float:
        value = float(number)
        if not math.isfinite(value):
            raise ProtocolError(f"{what} holds {number}, which is too large for a float")
        return value

    def float_sized_int(number: str) -> int:
        value = int(number)
        try:
            float(value)
        except OverflowError:
            raise ProtocolError(f"{what} holds {number}, which is too large for a float") from None
        return value

    try:
        return json.loads(
            text,
            object_pairs_hook=no_duplicate_members,
            parse_constant=no_constants,
            parse_float=finite_float,
            parse_int=float_sized_int,
        )
    except (ValueError, RecursionError) as error:
        # JSONDecodeError is a ValueError. So is the error Python raises for an integer too long
        # to convert, and nesting too deep for the parser raises RecursionError.
        raise ProtocolError(f"{what} is not valid JSON or is too deep to read: {error}") from None


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def decode_reply(body: bytes) -> Reply:
    """Read a reply's body, or raise ProtocolError if it breaks the envelope."""
    value = decode_json(body, "the reply")
    if not isinstance(value, dict):
        raise ProtocolError(f"a reply must be a JSON object, got {type(value).__name__}")
    unknown = sorted(set(value) - _REPLY_MEMBERS)
    if unknown:
        raise ProtocolError(f"the reply has unknown members: {', '.join(unknown)}")
    if value.get("jsonrpc") != JSONRPC:
        raise ProtocolError(
            f'the reply\'s jsonrpc must be "{JSONRPC}", got {value.get("jsonrpc")!r}'
        )
    if "id" not in value:
        raise ProtocolError("the reply has no id")
    reply_id = value["id"]
    if reply_id is not None and not (_is_int(reply_id) and 0 <= reply_id <= MAX_ID):
        raise ProtocolError(f"the reply's id must be null or an integer from 0 to {MAX_ID}")
    has_result = "result" in value
    has_error = "error" in value
    if has_result == has_error:
        raise ProtocolError("a reply must have exactly one of result and error")
    if has_result:
        return Reply(id=reply_id, result=value["result"])
    return Reply(id=reply_id, error=_decode_error(value["error"]))


def _decode_error(error: Any) -> ErrorObject:
    if not isinstance(error, dict):
        raise ProtocolError("the reply's error must be an object")
    unknown = sorted(set(error) - _ERROR_MEMBERS)
    if unknown:
        raise ProtocolError(f"the reply's error has unknown members: {', '.join(unknown)}")
    code = error.get("code")
    if not isinstance(code, int) or isinstance(code, bool):
        raise ProtocolError("the reply's error code must be an integer")
    message = error.get("message")
    if not isinstance(message, str):
        raise ProtocolError("the reply's error message must be a string")
    return ErrorObject(code=code, message=message, data=error.get("data"))
