"""The event log, `events.jsonl` (decisions 0004 and 0007).

A JSON Lines file: a header line, then one entry per line. The log is append-only. The core never
reads inside an observation or an action: each is a payload of bytes, stored as text, as base64, or
as a blob file beside the log when it is over 1 MiB, and handed back as the same bytes.

The writer writes version 2, whose `end` entry holds the run's scores and its outcome, as decision
0007 sets. The reader reads version 1 too, whose `end` entry holds neither.
"""

import base64
import hashlib
import json
import math
import os
import re
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import IO, Any, Literal, Self

# The strict-JSON helpers are shared with the run record, so the two files read the same way.
from bulwark_core.runs import (
    _RUN_ID,
    MAX_SEED,
    RunRecordError,
    _check_json,
    _no_duplicates,
    _parse_float,
    _reject_constant,
)

EVENTS_FORMAT_NAME = "bulwark-events"
KNOWN_EVENTS_VERSIONS = (1, 2)
EVENTS_VERSION = 2  # the version the writer writes
EVENTS_FORMAT = f"{EVENTS_FORMAT_NAME}/{EVENTS_VERSION}"
EVENTS_FILE = "events.jsonl"
BLOBS_DIR = "blobs"
MAX_INLINE_BYTES = 1_048_576  # a payload over this many bytes goes in a blob file
MAX_INT = MAX_SEED  # RFC 8259: integers beyond 2^53 - 1 may not read back the same

KINDS = ("reset", "observation", "actions", "results", "step", "end")
END_REASONS = ("done", "stopped", "error")

_BLOB = re.compile(r"sha256:(?P<hex>[0-9a-f]{64})")
_FORMAT = re.compile(r"(?P<name>[^/]+)/(?P<version>[0-9]+)")
_CREATE_APPEND = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_APPEND | getattr(os, "O_BINARY", 0)

_BASE_FIELDS = {"seq", "step", "t", "kind"}
_KIND_FIELDS: dict[str, set[str]] = {
    "reset": set(),
    "observation": {"data"},
    "actions": {"data"},
    "results": {"results"},
    "step": {"count"},
    "end": {"reason", "message"},
}
# Version 2 adds the scores to a done or stopped end, and the outcome to a done end (decision 0007).
_END_FIELDS_V2: dict[str, set[str]] = {
    "done": {"reason", "message", "scores", "outcome"},
    "stopped": {"reason", "message", "scores"},
    "error": {"reason", "message"},
}
_SCORE_FIELDS = {"name", "direction", "value"}


class EventLogError(ValueError):
    """An event log is invalid, or an events.jsonl file does not read as a known log."""


class UnknownEventsFormatError(EventLogError):
    """An events.jsonl header has a format value this reader does not know."""


class Outcome(StrEnum):
    """How an episode that ended came out for the agent, as the game decided it."""

    WIN = "win"
    LOSS = "loss"


class Direction(StrEnum):
    """Which way a score is better: a higher value, or a lower one."""

    HIGHER = "higher"
    LOWER = "lower"


@dataclass(frozen=True)
class Score:
    """One score of a run: its name, the way it is better, and its value.

    The value is an integer from -(2^53 - 1) to 2^53 - 1, or a finite float, so that it reads
    back from the log as the same number.
    """

    name: str
    direction: Direction
    value: int | float


@dataclass(frozen=True)
class ActionResult:
    """What the adapter said about one action: accepted, or refused with the pack's own reason."""

    status: Literal["accepted", "refused"]
    reason: str | None = None


@dataclass(frozen=True)
class Entry:
    """One log entry. Only the fields of its `kind` are set; the rest stay None."""

    seq: int
    step: int
    t: float
    kind: str
    data: bytes | None = None  # observation
    actions: tuple[bytes, ...] | None = None  # actions
    results: tuple[ActionResult, ...] | None = None  # results
    count: int | None = None  # step
    reason: str | None = None  # end
    message: str | None = None  # end
    scores: tuple[Score, ...] | None = None  # a done or stopped end, from version 2
    outcome: Outcome | None = None  # a done end, from version 2, when the game decided one


@dataclass(frozen=True)
class EventLog:
    """A log as read back.

    `complete` is true when the last entry is `end`. `torn_bytes` counts the bytes after the last
    newline, which were dropped. `version` is the format version the header names, or None when
    the log has no complete header line. The file itself is never changed.
    """

    run: str
    entries: tuple[Entry, ...]
    complete: bool
    torn_bytes: int
    version: int | None = None


def _check_string(value: object, label: str) -> None:
    try:
        _check_json(value, label)
    except RunRecordError as error:
        raise EventLogError(str(error)) from None


def _check_int(value: object, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= MAX_INT:
        raise EventLogError(f"{label} must be an integer from 0 to {MAX_INT}, got {value!r}")
    return value


def check_scores(scores: object) -> tuple[Score, ...]:
    """Return the scores as a tuple, or raise EventLogError if the log could not hold them.

    There must be at least one. Each is a Score with a non-empty name no other score has, a
    Direction, and a value the log can hold.
    """
    if isinstance(scores, str | bytes) or not isinstance(scores, Sequence):
        raise EventLogError(f"scores must be a list of Score, got {type(scores).__name__}")
    checked = tuple(scores)
    if not checked:
        raise EventLogError("scores must hold at least one score")
    names: set[str] = set()
    for score in checked:
        if not isinstance(score, Score):
            raise EventLogError(f"each score must be a Score, got {type(score).__name__}")
        check_score_name(score.name)
        if score.name in names:
            raise EventLogError(f"two scores are named {score.name!r}")
        names.add(score.name)
        if not isinstance(score.direction, Direction):
            raise EventLogError(f"score {score.name!r}: direction must be a Direction")
        check_score_value(score.value, score.name)
    return checked


def check_score_name(name: object) -> str:
    """Return the name, or raise EventLogError if it is not a non-empty string the log can hold."""
    if not isinstance(name, str) or not name:
        raise EventLogError(f"a score's name must be a non-empty string, got {name!r}")
    _check_string(name, "a score's name")
    return name


def check_score_value(value: object, name: str) -> int | float:
    """Return the value, or raise EventLogError if the log could not hold it as the same number."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise EventLogError(f"score {name!r}: the value must be a number, got {value!r}")
    if isinstance(value, int) and not -MAX_INT <= value <= MAX_INT:
        raise EventLogError(f"score {name!r}: an integer value must be within 2^53 - 1")
    if isinstance(value, float) and not math.isfinite(value):
        raise EventLogError(f"score {name!r}: the value must be finite, got {value!r}")
    return value


def _check_bytes(value: object) -> bytes:
    if not isinstance(value, bytes | bytearray):
        raise EventLogError(f"a payload must be bytes, got {type(value).__name__}")
    return bytes(value)


class EventLogWriter:
    """Appends entries to a new `events.jsonl` in a run folder.

    The folder's name is the run id. Every method checks its input before it writes anything, so a
    refused call leaves the log as it was. A payload over 1 MiB is written to `blobs/` first, so no
    complete line points at a missing file. After `end`, or after a failed write, the writer is
    closed and refuses every call.
    """

    def __init__(self, folder: Path, *, clock: Callable[[], float] = time.monotonic) -> None:
        if not _RUN_ID.fullmatch(folder.name):
            raise EventLogError(f"folder name {folder.name!r} is not a run id")
        self._folder = folder
        self._clock = clock
        self._started = clock()
        self._seq = 0
        self._step = 0
        self._last_actions: int | None = None  # the size of the actions entry just written
        path = folder / EVENTS_FILE
        try:
            fd = os.open(path, _CREATE_APPEND)
        except FileExistsError:
            raise EventLogError(f"{path}: the log already exists") from None
        self._handle: IO[bytes] | None = os.fdopen(fd, "ab")
        self._write({"format": EVENTS_FORMAT, "run": folder.name}, final=False)

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def close(self) -> None:
        """Close the file. Safe to call twice."""
        if self._handle is not None:
            self._handle.close()
            self._handle = None

    @property
    def step_count(self) -> int:
        """How many steps the entries so far record."""
        return self._step

    def reset(self) -> None:
        """Log that the core called the adapter's `reset`."""
        self._append("reset", {})

    def observation(self, data: bytes) -> None:
        """Log one observation, as the bytes the adapter handed over."""
        raw = _check_bytes(data)
        self._append("observation", {"data": self._payload(raw)})

    def actions(self, data: list[bytes]) -> None:
        """Log the actions, in the order they will be sent. Write this before sending them."""
        raws = [_check_bytes(item) for item in data]
        self._append("actions", {"data": [self._payload(raw) for raw in raws]})

    def results(self, results: list[ActionResult]) -> None:
        """Log the adapter's answer to each action, in the same order.

        It must directly follow an `actions` entry and hold one result per action.
        """
        if self._last_actions is None:
            raise EventLogError("results must directly follow an actions entry")
        if len(results) != self._last_actions:
            raise EventLogError(f"{len(results)} results for {self._last_actions} actions")
        self._append("results", {"results": [_result_json(result) for result in results]})

    def step(self, count: int) -> None:
        """Log that the adapter's `step` returned. The entry's `step` includes `count`."""
        _check_int(count, "count")
        if self._step + count > MAX_INT:
            raise EventLogError(f"the step total would pass {MAX_INT}")
        self._append("step", {"count": count}, advance=count)

    def end(
        self,
        reason: str,
        message: str | None = None,
        *,
        scores: Sequence[Score] | None = None,
        outcome: Outcome | None = None,
    ) -> None:
        """Log the end of the run, flush it to disk and close the file.

        A `done` or `stopped` end must hold the scores of the last logged observation. A `done`
        end also holds the outcome, None when the game decided none. A `stopped` end has no
        outcome, and an `error` end holds neither, as decision 0007 sets.
        """
        if reason not in END_REASONS:
            raise EventLogError(f"end reason must be one of {END_REASONS}, got {reason!r}")
        if message is not None:
            if not isinstance(message, str):
                raise EventLogError("message must be a string or None")
            _check_string(message, "message")
        if outcome is not None and not isinstance(outcome, Outcome):
            raise EventLogError(f"outcome must be an Outcome or None, got {outcome!r}")
        fields: dict[str, Any] = {"reason": reason, "message": message}
        if reason == "error":
            if scores is not None or outcome is not None:
                raise EventLogError("an error end holds no scores and no outcome")
        else:
            if scores is None:
                raise EventLogError(f"a {reason} end must hold the run's scores")
            fields["scores"] = [_score_json(score) for score in check_scores(scores)]
            if reason == "done":
                fields["outcome"] = None if outcome is None else outcome.value
            elif outcome is not None:
                raise EventLogError("a stopped end holds no outcome")
        self._append("end", fields, final=True)

    def _payload(self, raw: bytes) -> dict[str, Any]:
        if len(raw) > MAX_INLINE_BYTES:
            digest = hashlib.sha256(raw).hexdigest()
            self._write_blob(digest, raw)
            return {"blob": f"sha256:{digest}", "size": len(raw)}
        try:
            return {"text": raw.decode("utf-8")}
        except UnicodeDecodeError:
            return {"base64": base64.b64encode(raw).decode("ascii")}

    def _write_blob(self, digest: str, raw: bytes) -> None:
        if self._handle is None:
            raise EventLogError("the log is closed")
        folder = self._folder / BLOBS_DIR
        folder.mkdir(exist_ok=True)
        final = folder / digest
        if final.exists():  # the same hash means the same bytes
            return
        tmp = folder / (digest + ".tmp")
        with tmp.open("wb") as handle:
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, final)

    def _append(
        self, kind: str, fields: dict[str, Any], *, advance: int = 0, final: bool = False
    ) -> None:
        elapsed = self._clock() - self._started
        if not isinstance(elapsed, int | float) or not 0 <= elapsed <= MAX_INT:
            raise EventLogError(f"the clock gave an elapsed time of {elapsed!r}")
        entry = {
            "seq": self._seq,
            "step": self._step + advance,
            "t": float(elapsed),
            "kind": kind,
            **fields,
        }
        self._write(entry, final=final)
        self._seq += 1
        self._step += advance
        self._last_actions = len(fields["data"]) if kind == "actions" else None

    def _write(self, entry: dict[str, Any], *, final: bool) -> None:
        if self._handle is None:
            raise EventLogError("the log is closed")
        line = json.dumps(entry, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        try:
            self._handle.write(line.encode("utf-8") + b"\n")
            self._handle.flush()
            if final:
                os.fsync(self._handle.fileno())
        except BaseException:
            self.close()  # a failed write may leave a torn line, so nothing more is appended
            raise
        if final:
            self.close()


def _score_json(score: Score) -> dict[str, Any]:
    return {"name": score.name, "direction": score.direction.value, "value": score.value}


def _result_json(result: ActionResult) -> dict[str, Any]:
    if not isinstance(result, ActionResult):
        raise EventLogError(f"a result must be an ActionResult, got {type(result).__name__}")
    if result.status == "accepted":
        if result.reason is not None:
            raise EventLogError("an accepted result has no reason")
        return {"status": "accepted"}
    if result.status == "refused":
        if result.reason is not None:
            if not isinstance(result.reason, str):
                raise EventLogError("a refusal's reason must be a string or None")
            _check_string(result.reason, "reason")
        return {"status": "refused", "reason": result.reason}
    raise EventLogError(f"result status must be accepted or refused, got {result.status!r}")


def read_events(folder: Path) -> EventLog:
    """Read and strictly check `events.jsonl` in a run folder.

    A torn last line is dropped and counted in `torn_bytes`. Anything else wrong raises
    EventLogError, naming the file and the line. Blobs are read and checked against their size
    and hash. Nothing is repaired.
    """
    path = folder / EVENTS_FILE
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        raise EventLogError(f"{path}: no event log") from None
    end = raw.rfind(b"\n") + 1  # splits on \n only, never on U+2028 and the like
    torn = len(raw) - end
    lines = raw[:end].split(b"\n")[:-1]
    if not lines:
        return EventLog(run=folder.name, entries=(), complete=False, torn_bytes=torn)
    version = _check_header(_load(lines[0], path, 1), folder, path)
    entries: list[Entry] = []
    for number, line in enumerate(lines[1:], start=2):
        if entries and entries[-1].kind == "end":
            raise EventLogError(f"{path}: line {number}: an entry after end")
        obj = _load(line, path, number)
        try:
            previous = entries[-1] if entries else None
            entries.append(_entry(obj, len(entries), previous, folder, version))
        except EventLogError as error:
            raise EventLogError(f"{path}: line {number}: {error}") from None
    complete = bool(entries) and entries[-1].kind == "end"
    return EventLog(
        run=folder.name,
        entries=tuple(entries),
        complete=complete,
        torn_bytes=torn,
        version=version,
    )


def _load(line: bytes, path: Path, number: int) -> dict[str, Any]:
    try:
        value = json.loads(
            line.decode("utf-8"),
            parse_constant=_reject_constant,
            parse_float=_parse_float,
            object_pairs_hook=_no_duplicates,
        )
    except RecursionError:
        raise EventLogError(f"{path}: line {number}: nests too deeply to read") from None
    except ValueError as error:  # UnicodeDecodeError and JSONDecodeError are both ValueErrors
        raise EventLogError(f"{path}: line {number}: not valid JSON: {error}") from None
    if not isinstance(value, dict):
        raise EventLogError(f"{path}: line {number}: must be a JSON object")
    return value


def _check_header(header: dict[str, Any], folder: Path, path: Path) -> int:
    """Check the header line, and return the format version it names."""
    value = header.get("format")
    formats = {f"{EVENTS_FORMAT_NAME}/{v}": v for v in KNOWN_EVENTS_VERSIONS}
    version = formats.get(value) if isinstance(value, str) else None
    if version is None:
        match = _FORMAT.fullmatch(value) if isinstance(value, str) else None
        known = ", ".join(formats)
        if match and match["name"] == EVENTS_FORMAT_NAME:
            raise UnknownEventsFormatError(
                f"{path}: format {value!r} is an unknown version. This bulwark reads {known}. "
                "Update bulwark to read it."
            )
        raise EventLogError(f"{path}: format {value!r} is not a bulwark event log")
    if set(header) != {"format", "run"}:
        raise EventLogError(f"{path}: line 1: the header must hold exactly format and run")
    if not isinstance(header["run"], str) or not _RUN_ID.fullmatch(header["run"]):
        raise EventLogError(f"{path}: line 1: run {header['run']!r} is not a run id")
    if header["run"] != folder.name:
        raise EventLogError(
            f"{path}: line 1: run id {header['run']!r} does not match folder {folder.name!r}"
        )
    return version


def _entry(
    obj: dict[str, Any], expected_seq: int, previous: Entry | None, folder: Path, version: int
) -> Entry:
    kind = obj.get("kind")
    if not isinstance(kind, str) or kind not in KINDS:
        raise EventLogError(f"unknown kind {kind!r}")
    keys = _BASE_FIELDS | _KIND_FIELDS[kind]
    if kind == "end" and version >= 2:
        reason = obj.get("reason")
        if not isinstance(reason, str) or reason not in END_REASONS:
            raise EventLogError(f"end reason must be one of {END_REASONS}")
        keys = _BASE_FIELDS | _END_FIELDS_V2[reason]
    if set(obj) != keys:
        raise EventLogError(
            f"a {kind} entry has missing fields {sorted(keys - set(obj))} "
            f"and unknown {sorted(set(obj) - keys)}"
        )
    seq = _check_int(obj["seq"], "seq")
    if seq != expected_seq:
        raise EventLogError(f"seq is {seq}, expected {expected_seq}")
    step = _check_int(obj["step"], "step")
    # Only a step entry moves the count, and its own step already includes its count.
    previous_step = previous.step if previous else 0
    advance = _check_int(obj["count"], "count") if kind == "step" else 0
    if step != previous_step + advance:
        raise EventLogError(f"step is {step}, expected {previous_step + advance}")
    t = obj["t"]
    if isinstance(t, bool) or not isinstance(t, int | float) or not 0 <= t <= MAX_INT:
        raise EventLogError(f"t must be a number of seconds, got {t!r}")
    entry = Entry(seq=seq, step=step, t=float(t), kind=kind)
    if kind == "observation":
        return Entry(seq, step, float(t), kind, data=_read_payload(obj["data"], folder))
    if kind == "actions":
        items = obj["data"]
        if not isinstance(items, list):
            raise EventLogError("data must be a list of payloads")
        actions = tuple(_read_payload(item, folder) for item in items)
        return Entry(seq, step, float(t), kind, actions=actions)
    if kind == "results":
        items = obj["results"]
        if not isinstance(items, list):
            raise EventLogError("results must be a list")
        if previous is None or previous.kind != "actions" or previous.actions is None:
            raise EventLogError("results must directly follow an actions entry")
        if len(items) != len(previous.actions):
            raise EventLogError(f"{len(items)} results for {len(previous.actions)} actions")
        return Entry(seq, step, float(t), kind, results=tuple(_read_result(i) for i in items))
    if kind == "step":
        return Entry(seq, step, float(t), kind, count=_check_int(obj["count"], "count"))
    if kind == "end":
        reason, message = obj["reason"], obj["message"]
        if not isinstance(reason, str) or reason not in END_REASONS:
            raise EventLogError(f"end reason must be one of {END_REASONS}")
        if message is not None and not isinstance(message, str):
            raise EventLogError("message must be a string or null")
        _check_string(message, "message")
        scores = _read_scores(obj["scores"]) if "scores" in obj else None
        outcome = _read_outcome(obj["outcome"]) if "outcome" in obj else None
        return Entry(
            seq,
            step,
            float(t),
            kind,
            reason=reason,
            message=message,
            scores=scores,
            outcome=outcome,
        )
    return entry


def _read_scores(items: object) -> tuple[Score, ...]:
    if not isinstance(items, list):
        raise EventLogError("scores must be a list")
    scores: list[Score] = []
    for item in items:
        if not isinstance(item, dict) or set(item) != _SCORE_FIELDS:
            raise EventLogError(f"a score holds exactly name, direction and value, got {item!r}")
        name = check_score_name(item["name"])
        direction = item["direction"]
        if direction not in ("higher", "lower"):
            raise EventLogError(f"score {name!r}: direction must be higher or lower")
        scores.append(Score(name, Direction(direction), item["value"]))
    return check_scores(scores)


def _read_outcome(value: object) -> Outcome | None:
    if value is None:
        return None
    if value not in ("win", "loss"):
        raise EventLogError(f"outcome must be win, loss or null, got {value!r}")
    return Outcome(value)


def _read_result(item: object) -> ActionResult:
    if not isinstance(item, dict):
        raise EventLogError("a result must be an object")
    status = item.get("status")
    if status == "accepted" and set(item) == {"status"}:
        return ActionResult("accepted")
    if status == "refused" and set(item) == {"status", "reason"}:
        reason = item["reason"]
        if reason is not None and not isinstance(reason, str):
            raise EventLogError("a refusal's reason must be a string or null")
        _check_string(reason, "reason")
        return ActionResult("refused", reason)
    raise EventLogError(f"a result must be accepted, or refused with a reason, got {item!r}")


def _read_payload(item: object, folder: Path) -> bytes:
    if not isinstance(item, dict):
        raise EventLogError("a payload must be an object")
    keys = set(item)
    if keys == {"text"}:
        return _read_text(item["text"])
    if keys == {"base64"}:
        return _read_base64(item["base64"])
    if keys == {"blob", "size"}:
        return _read_blob(item["blob"], item["size"], folder)
    raise EventLogError(f"a payload holds exactly one of text, base64 or blob, got {sorted(keys)}")


def _read_text(text: object) -> bytes:
    if not isinstance(text, str):
        raise EventLogError("text must be a string")
    try:
        raw = text.encode("utf-8")
    except UnicodeEncodeError:
        raise EventLogError("text is not valid Unicode") from None
    if len(raw) > MAX_INLINE_BYTES:
        raise EventLogError("text is over 1 MiB, so it belongs in a blob")
    return raw


def _read_base64(encoded: object) -> bytes:
    if not isinstance(encoded, str) or not encoded.isascii():
        raise EventLogError("base64 must be an ASCII string")
    try:
        raw = base64.b64decode(encoded, validate=True)
    except ValueError:
        raise EventLogError("base64 is not valid standard base64") from None
    if base64.b64encode(raw).decode("ascii") != encoded:
        raise EventLogError("base64 is not in its one canonical form")
    if len(raw) > MAX_INLINE_BYTES:
        raise EventLogError("base64 is over 1 MiB, so it belongs in a blob")
    try:
        raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw
    raise EventLogError("base64 holds valid UTF-8, so it belongs in text")


def _read_blob(name: object, size: object, folder: Path) -> bytes:
    match = _BLOB.fullmatch(name) if isinstance(name, str) else None
    if match is None:
        raise EventLogError(f"blob must be sha256: and 64 lowercase hex digits, got {name!r}")
    expected = _check_int(size, "size")
    if expected <= MAX_INLINE_BYTES:
        raise EventLogError("a blob is over 1 MiB; a smaller payload belongs inline")
    path = folder / BLOBS_DIR / match["hex"]
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        raise EventLogError(f"{path} is missing") from None
    if len(raw) != expected:
        raise EventLogError(f"{path} holds {len(raw)} bytes, the entry says {expected}")
    if hashlib.sha256(raw).hexdigest() != match["hex"]:
        raise EventLogError(f"{path}: SHA-256 does not match its name")
    return raw
