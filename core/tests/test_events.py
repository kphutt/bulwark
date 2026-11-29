"""The event log: order, append-only, byte-for-byte payloads, torn tails (decision 0004)."""

import base64
import hashlib
import itertools
import json
import os
from dataclasses import FrozenInstanceError
from pathlib import Path
from typing import Any

import pytest

from bulwark_core.events import (
    ActionResult,
    Direction,
    EventLogError,
    EventLogWriter,
    Score,
    UnknownEventsFormatError,
    read_events,
)

RUN = "20261128-213455-3fa9c1"
LIMIT = 1_048_576  # written out, so a changed constant in the code fails the tests
SCORES = (Score("waves", Direction.HIGHER, 3),)  # a done or stopped end must hold scores


def folder_for(tmp_path: Path) -> Path:
    folder = tmp_path / RUN
    folder.mkdir()
    return folder


class Clock:
    """A clock that moves 0.5 seconds on every call."""

    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        self.now += 0.5
        return self.now


def lines(folder: Path) -> list[bytes]:
    return (folder / "events.jsonl").read_bytes().split(b"\n")[:-1]


def test_entries_read_back_in_the_order_written(tmp_path: Path) -> None:
    folder = folder_for(tmp_path)
    with EventLogWriter(folder, clock=Clock()) as log:
        log.reset()
        log.observation(b'{"wave":1}')
        log.actions([b'{"place":"duo"}', b"second"])
        log.results([ActionResult("accepted"), ActionResult("refused", "Not enough copper.")])
        log.step(60)
        log.step(5)
        log.end("stopped", "limit reached", scores=SCORES)
    result = read_events(folder)
    assert result.run == RUN
    assert result.complete
    assert result.torn_bytes == 0
    kinds = [e.kind for e in result.entries]
    assert kinds == ["reset", "observation", "actions", "results", "step", "step", "end"]
    assert [e.seq for e in result.entries] == [0, 1, 2, 3, 4, 5, 6]
    assert [e.step for e in result.entries] == [0, 0, 0, 0, 60, 65, 65]
    assert [e.t for e in result.entries] == [0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5]
    obs, acts, res = result.entries[1], result.entries[2], result.entries[3]
    assert obs.data == b'{"wave":1}'
    assert acts.actions == (b'{"place":"duo"}', b"second")
    assert res.results == (ActionResult("accepted"), ActionResult("refused", "Not enough copper."))
    assert result.entries[4].count == 60
    assert result.entries[6].reason == "stopped"
    assert result.entries[6].message == "limit reached"


def test_the_written_file_matches_the_decision_example(tmp_path: Path) -> None:
    folder = folder_for(tmp_path)
    with EventLogWriter(folder, clock=Clock()) as log:
        log.reset()
        log.observation(b'{"wave":1}')
        log.actions([b"a"])
        log.results([ActionResult("refused", None)])
        log.end("done", scores=SCORES)
    assert (folder / "events.jsonl").read_bytes() == (
        b'{"format":"bulwark-events/2","run":"20261128-213455-3fa9c1"}\n'
        b'{"seq":0,"step":0,"t":0.5,"kind":"reset"}\n'
        b'{"seq":1,"step":0,"t":1.0,"kind":"observation","data":{"text":"{\\"wave\\":1}"}}\n'
        b'{"seq":2,"step":0,"t":1.5,"kind":"actions","data":[{"text":"a"}]}\n'
        b'{"seq":3,"step":0,"t":2.0,"kind":"results","results":[{"status":"refused","reason":null}]}\n'
        b'{"seq":4,"step":0,"t":2.5,"kind":"end","reason":"done","message":null,'
        b'"scores":[{"name":"waves","direction":"higher","value":3}],"outcome":null}\n'
    )


def test_an_append_never_changes_earlier_bytes(tmp_path: Path) -> None:
    folder = folder_for(tmp_path)
    log = EventLogWriter(folder, clock=Clock())
    path = folder / "events.jsonl"
    snapshots = [path.read_bytes()]
    log.reset()
    snapshots.append(path.read_bytes())
    log.observation(b"a\xff")
    snapshots.append(path.read_bytes())
    log.step(1)
    snapshots.append(path.read_bytes())
    log.end("done", scores=SCORES)
    snapshots.append(path.read_bytes())
    for small, big in itertools.pairwise(snapshots):
        assert big.startswith(small)
        assert len(big) > len(small)


@pytest.mark.parametrize(
    "payload",
    [
        b"",
        b'{"a":1,  "b" : [1,2]}\n',
        'café \U0001f600 \u2028 \u0085 \r\n tab\t quote" back\\'.encode(),
        b"\xef\xbb\xbfbom",
        bytes(range(256)),
        b"\xff\xfe\x00\x01",
        b"\xed\xa0\x80",  # an encoded lone surrogate: not valid UTF-8
        b"x" * LIMIT,
        b"\xff" * LIMIT,
        b"y" * (LIMIT + 1),
        bytes(range(256)) * 5000,
    ],
)
def test_an_observation_round_trips_byte_for_byte(tmp_path: Path, payload: bytes) -> None:
    folder = folder_for(tmp_path)
    with EventLogWriter(folder) as log:
        log.observation(payload)
        log.actions([payload, b"z"])
    entries = read_events(folder).entries
    assert entries[0].data == payload
    assert entries[1].actions == (payload, b"z")


def test_each_payload_form_is_chosen_by_the_fixed_rules(tmp_path: Path) -> None:
    folder = folder_for(tmp_path)
    big = b"b" * (LIMIT + 1)
    with EventLogWriter(folder) as log:
        log.observation(b"plain")
        log.observation(b"\xff\x00")
        log.observation(big)
        log.observation(b"c" * LIMIT)
        log.observation(b"\xff" * (LIMIT + 1))
    body = [json.loads(line) for line in lines(folder)[1:]]
    assert body[0]["data"] == {"text": "plain"}
    assert body[1]["data"] == {"base64": base64.b64encode(b"\xff\x00").decode()}
    digest = hashlib.sha256(big).hexdigest()
    assert body[2]["data"] == {"blob": f"sha256:{digest}", "size": len(big)}
    assert body[3]["data"] == {"text": "c" * LIMIT}
    assert set(body[4]["data"]) == {"blob", "size"}  # over the limit wins over "not UTF-8"
    assert (folder / "blobs" / digest).read_bytes() == big
    assert len(list((folder / "blobs").iterdir())) == 2
    assert not list((folder / "blobs").glob("*.tmp"))


def test_a_repeated_blob_is_stored_once(tmp_path: Path) -> None:
    folder = folder_for(tmp_path)
    big = b"b" * (LIMIT + 1)
    digest = hashlib.sha256(big).hexdigest()
    with EventLogWriter(folder) as log:
        log.observation(big)
        blob = folder / "blobs" / digest
        blob.write_bytes(b"sentinel")  # a second write would replace this; the writer skips
        log.observation(big)
    assert blob.read_bytes() == b"sentinel"
    assert len(list((folder / "blobs").iterdir())) == 1


def test_a_blob_is_written_before_the_line_that_names_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = folder_for(tmp_path)
    big = b"b" * (LIMIT + 1)
    digest = hashlib.sha256(big).hexdigest()
    log = EventLogWriter(folder)
    seen: list[bool] = []
    real = log._write

    def spy(entry: dict[str, object], *, final: bool) -> None:
        seen.append((folder / "blobs" / digest).exists())
        real(entry, final=final)

    monkeypatch.setattr(log, "_write", spy)
    log.observation(big)
    assert seen == [True]
    log.close()


def test_a_torn_last_line_is_dropped_and_reported_never_repaired(tmp_path: Path) -> None:
    folder = folder_for(tmp_path)
    with EventLogWriter(folder) as log:
        log.reset()
        log.observation(b"x")
    path = folder / "events.jsonl"
    whole = path.read_bytes()
    torn = b'{"seq":2,"step":0,"t":1.0,"kind":"obs'
    path.write_bytes(whole + torn)
    result = read_events(folder)
    assert [e.seq for e in result.entries] == [0, 1]
    assert result.torn_bytes == len(torn)
    assert not result.complete
    assert path.read_bytes() == whole + torn


def test_a_torn_tail_that_is_complete_json_is_still_dropped(tmp_path: Path) -> None:
    folder = folder_for(tmp_path)
    with EventLogWriter(folder) as log:
        log.reset()
    path = folder / "events.jsonl"
    tail = b'{"seq":1,"step":0,"t":1.0,"kind":"reset"}'  # no newline: not yet written whole
    path.write_bytes(path.read_bytes() + tail)
    result = read_events(folder)
    assert len(result.entries) == 1
    assert result.torn_bytes == len(tail)


def test_a_log_with_no_end_is_incomplete(tmp_path: Path) -> None:
    folder = folder_for(tmp_path)
    with EventLogWriter(folder) as log:
        log.reset()
    result = read_events(folder)
    assert len(result.entries) == 1
    assert not result.complete
    assert result.torn_bytes == 0


@pytest.mark.parametrize("content", [b"", b'{"format":"bulwark-events/1","run":"2026112', b"x"])
def test_a_log_with_no_complete_header_is_empty_and_incomplete(
    tmp_path: Path, content: bytes
) -> None:
    folder = folder_for(tmp_path)
    (folder / "events.jsonl").write_bytes(content)
    result = read_events(folder)
    assert result.entries == ()
    assert not result.complete
    assert result.torn_bytes == len(content)


def test_a_header_only_log_is_empty_and_incomplete(tmp_path: Path) -> None:
    folder = folder_for(tmp_path)
    EventLogWriter(folder).close()
    result = read_events(folder)
    assert result.entries == ()
    assert not result.complete
    assert result.torn_bytes == 0


def test_the_file_is_closed_after_end(tmp_path: Path) -> None:
    folder = folder_for(tmp_path)
    log = EventLogWriter(folder)
    log.end("error", "boom")
    with pytest.raises(EventLogError, match="closed"):
        log.reset()
    log.close()
    assert read_events(folder).entries[-1].reason == "error"


def test_the_writer_refuses_an_existing_log_and_a_bad_folder_name(tmp_path: Path) -> None:
    folder = folder_for(tmp_path)
    EventLogWriter(folder).close()
    before = (folder / "events.jsonl").read_bytes()
    with pytest.raises(EventLogError, match="already exists"):
        EventLogWriter(folder)
    assert (folder / "events.jsonl").read_bytes() == before
    other = tmp_path / "not-a-run"
    other.mkdir()
    with pytest.raises(EventLogError, match="not a run id"):
        EventLogWriter(other)
    assert not (other / "events.jsonl").exists()


def test_a_missing_log_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(EventLogError, match="no event log"):
        read_events(folder_for(tmp_path))


def test_step_count_follows_the_entries(tmp_path: Path) -> None:
    with EventLogWriter(folder_for(tmp_path)) as log:
        assert log.step_count == 0
        log.step(3)
        log.step(4)
        assert log.step_count == 7


def test_unknown_versions_and_foreign_formats_are_refused(tmp_path: Path) -> None:
    folder = folder_for(tmp_path)
    path = folder / "events.jsonl"
    path.write_bytes(b'{"format":"bulwark-events/3","run":"' + RUN.encode() + b'"}\n')
    with pytest.raises(
        UnknownEventsFormatError, match=r"unknown version.*bulwark-events/1, bulwark-events/2\."
    ):
        read_events(folder)
    for value in ("bulwark-run/1", "other/1", "bulwark-events/", "bulwark-events/\u0661", 5):
        path.write_bytes(json.dumps({"format": value, "run": RUN}).encode() + b"\n")
        with pytest.raises(EventLogError, match="not a bulwark event log") as info:
            read_events(folder)
        assert not isinstance(info.value, UnknownEventsFormatError)


def test_a_header_must_name_this_run_and_hold_only_two_fields(tmp_path: Path) -> None:
    folder = folder_for(tmp_path)
    path = folder / "events.jsonl"
    path.write_bytes(b'{"format":"bulwark-events/1","run":"20261128-213455-aaaaaa"}\n')
    with pytest.raises(EventLogError, match="does not match folder"):
        read_events(folder)
    path.write_bytes(b'{"format":"bulwark-events/1","run":"' + RUN.encode() + b'","x":1}\n')
    with pytest.raises(EventLogError, match="exactly format and run"):
        read_events(folder)


def test_the_inline_limit_is_one_mebibyte() -> None:
    from bulwark_core import events

    assert events.MAX_INLINE_BYTES == 1_048_576
    assert events.MAX_INT == 2**53 - 1


def test_a_refusal_with_no_reason_reads_back_and_non_ascii_text_is_written_raw(
    tmp_path: Path,
) -> None:
    folder = folder_for(tmp_path)
    with EventLogWriter(folder) as log:
        log.observation("café".encode())
        log.actions([b"a", b"b"])
        log.results([ActionResult("refused"), ActionResult("accepted")])
        log.end("done", "fin ✓", scores=SCORES)
    assert "café".encode() in (folder / "events.jsonl").read_bytes()
    assert "fin ✓".encode() in (folder / "events.jsonl").read_bytes()
    entries = read_events(folder).entries
    assert entries[2].results == (ActionResult("refused", None), ActionResult("accepted"))
    assert entries[3].message == "fin ✓"


def test_the_records_are_frozen(tmp_path: Path) -> None:
    folder = folder_for(tmp_path)
    with EventLogWriter(folder) as log:
        log.reset()
        log.end("done", scores=SCORES)
    result = read_events(folder)
    targets: list[Any] = [result, result.entries[0], ActionResult("accepted")]
    for target in targets:
        with pytest.raises(FrozenInstanceError):
            target.run = "x"


def test_leaving_the_with_block_closes_the_file(tmp_path: Path) -> None:
    folder = folder_for(tmp_path)
    with EventLogWriter(folder) as log:
        handle = log._handle
        assert handle is not None
        assert not handle.closed
    assert handle.closed
    with pytest.raises(EventLogError, match="closed"):
        log.reset()


def test_close_closes_the_handle_and_a_closed_writer_writes_no_blob(tmp_path: Path) -> None:
    folder = folder_for(tmp_path)
    log = EventLogWriter(folder)
    handle = log._handle
    assert handle is not None
    log.close()
    assert handle.closed
    log.close()
    with pytest.raises(EventLogError, match="closed"):
        log.observation(b"b" * 1_048_577)
    assert not (folder / "blobs").exists()


def test_data_is_flushed_before_each_fsync(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = folder_for(tmp_path)
    seen: list[tuple[int, int]] = []
    real = os.fsync

    def spy(fd: int) -> None:
        seen.append((os.fstat(fd).st_size, 0))
        real(fd)

    monkeypatch.setattr(os, "fsync", spy)
    big = b"b" * 1_048_577
    log = EventLogWriter(folder)
    log.observation(big)
    assert [size for size, _ in seen] == [1_048_577]  # the blob, fully written, then synced
    log.end("done", scores=SCORES)
    assert len(seen) == 2
    assert seen[1][0] == (folder / "events.jsonl").stat().st_size


def test_fields_a_kind_does_not_have_are_none(tmp_path: Path) -> None:
    folder = folder_for(tmp_path)
    with EventLogWriter(folder) as log:
        log.reset()
        log.end("done", scores=SCORES)
    first, last = read_events(folder).entries
    for field in ("data", "actions", "results", "count", "reason", "message"):
        assert getattr(first, field) is None
    for field in ("data", "actions", "results", "count"):
        assert getattr(last, field) is None
    assert ActionResult("accepted").reason is None


def test_results_must_directly_follow_actions_and_match_their_count(tmp_path: Path) -> None:
    folder = folder_for(tmp_path)
    log = EventLogWriter(folder)
    one = [ActionResult("accepted")]
    with pytest.raises(EventLogError, match="directly follow an actions"):
        log.results(one)
    log.actions([b"a", b"b"])
    for wrong in ([], one, one * 3):
        with pytest.raises(EventLogError, match=f"{len(wrong)} results for 2 actions"):
            log.results(wrong)
    log.results(one * 2)
    with pytest.raises(EventLogError, match="directly follow an actions"):
        log.results(one * 2)  # the actions entry was already answered
    log.actions([])
    log.reset()
    with pytest.raises(EventLogError, match="directly follow an actions"):
        log.results([])  # something else came in between
    log.actions([])
    log.results([])  # no actions, no results
    log.close()
    kinds = [e.kind for e in read_events(folder).entries]
    assert kinds == ["actions", "results", "actions", "reset", "actions", "results"]
