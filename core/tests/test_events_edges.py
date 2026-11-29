"""Event log edges: bad lines, bad values and bad payloads are errors, never repairs."""

import base64
import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

from bulwark_core.events import (
    ActionResult,
    EventLogError,
    EventLogWriter,
    read_events,
)

RUN = "20261128-213455-3fa9c1"
LIMIT = 1_048_576  # written out, so a changed constant in the code fails the tests
HEADER = b'{"format":"bulwark-events/1","run":"' + RUN.encode() + b'"}\n'
LONE = "\ud800"
HEX = "a" * 64
BIG = 1_048_577


def log_with(tmp_path: Path, *body: bytes) -> Path:
    folder = tmp_path / RUN
    folder.mkdir(parents=True)
    (folder / "events.jsonl").write_bytes(HEADER + b"".join(line + b"\n" for line in body))
    return folder


def entry(seq: int = 0, kind: str = "reset", **extra: Any) -> bytes:
    body = {"seq": seq, "step": 0, "t": 0.0, "kind": kind, **extra}
    return json.dumps(body, separators=(",", ":")).encode()


def obs(data: Any) -> bytes:
    return entry(0, "observation", data=data)


def test_a_bad_line_is_an_error_naming_file_and_line(tmp_path: Path) -> None:
    folder = log_with(tmp_path, entry(0), b"{not json}", entry(2))
    with pytest.raises(EventLogError, match=r"events\.jsonl: line 3: not valid JSON"):
        read_events(folder)


@pytest.mark.parametrize(
    ("line", "message"),
    [
        (b"", "not valid JSON"),
        (b"[]", "must be a JSON object"),
        (b'"x"', "must be a JSON object"),
        (b"\xff\xfe", "not valid JSON"),
        (b'{"seq":0,"seq":0,"step":0,"t":0,"kind":"reset"}', "duplicate key"),
        (b'{"seq":0,"step":0,"t":NaN,"kind":"reset"}', "not valid JSON"),
        (b'{"seq":0,"step":0,"t":Infinity,"kind":"reset"}', "not valid JSON"),
        (b'{"seq":0,"step":0,"t":-Infinity,"kind":"reset"}', "not valid JSON"),
        (b'{"seq":0,"step":0,"t":1e999,"kind":"reset"}', "too large"),
        (b'{"seq":0,"step":0,"t":-1e999,"kind":"reset"}', "too large"),
        (b'{"seq":1' + b"0" * 5000 + b',"step":0,"t":0,"kind":"reset"}', "not valid JSON"),
        (b"[" * 100000 + b"]" * 100000, "nests too deeply"),
        (b'{"a":' * 100000 + b"1" + b"}" * 100000, "nests too deeply"),
        (b'{"seq":0,"step":0,"t":0,"kind":"reset"}x', "not valid JSON"),
    ],
)
def test_bad_json_lines_are_errors(tmp_path: Path, line: bytes, message: str) -> None:
    with pytest.raises(EventLogError, match=message):
        read_events(log_with(tmp_path, line))


def test_a_deeply_nested_torn_tail_is_just_dropped(tmp_path: Path) -> None:
    folder = log_with(tmp_path, entry(0))
    with (folder / "events.jsonl").open("ab") as handle:
        handle.write(b"[" * 100000)
    result = read_events(folder)
    assert len(result.entries) == 1
    assert result.torn_bytes == 100000


def test_a_deeply_nested_header_is_an_error(tmp_path: Path) -> None:
    folder = tmp_path / RUN
    folder.mkdir()
    (folder / "events.jsonl").write_bytes(b"[" * 100000 + b"]" * 100000 + b"\n")
    with pytest.raises(EventLogError, match="line 1: nests too deeply"):
        read_events(folder)


@pytest.mark.parametrize(
    "fields",
    [
        {"seq": 1},  # skipped
        {"seq": -1},
        {"seq": True},
        {"seq": 0.0},
        {"seq": "0"},
        {"seq": 2**53},
        {"step": -1},
        {"step": 2**53},
        {"step": 1.5},
        {"step": False},
        {"t": -0.5},
        {"t": "1"},
        {"t": True},
        {"t": None},
        {"t": 2**53 + 1},
        {"kind": "nope"},
        {"kind": 3},
        {"kind": None},
    ],
)
def test_bad_base_fields_are_errors(tmp_path: Path, fields: dict[str, Any]) -> None:
    body: dict[str, Any] = {"seq": 0, "step": 0, "t": 0.0, "kind": "reset"} | fields
    folder = log_with(tmp_path, json.dumps(body).encode())
    with pytest.raises(EventLogError, match="line 2"):
        read_events(folder)


def test_a_seq_that_does_not_count_up_by_one_is_an_error(tmp_path: Path) -> None:
    for second in (0, 2):
        folder = log_with(tmp_path / str(second), entry(0), entry(second))
        with pytest.raises(EventLogError, match="seq is"):
            read_events(folder)


def test_t_and_step_edges_are_accepted(tmp_path: Path) -> None:
    top = b'{"seq":0,"step":9007199254740991,"t":0,"kind":"step","count":9007199254740991}'
    got = read_events(log_with(tmp_path, top)).entries[0]
    assert (got.t, got.step, got.count) == (0.0, 2**53 - 1, 2**53 - 1)
    assert isinstance(got.t, float)


def test_step_must_follow_the_counts_before_it(tmp_path: Path) -> None:
    cases = {
        "backwards": [entry(0, "step", count=60, step=60), entry(1, "reset", step=5)],
        "ahead": [entry(0, "reset", step=1)],
        "step_entry_short": [entry(0, "step", count=60, step=59)],
        "step_entry_long": [entry(0, "step", count=60, step=61)],
        "step_ignores_count": [entry(0, "step", count=60), entry(1, "reset")],
    }
    for name, body in cases.items():
        with pytest.raises(EventLogError, match="step is"):
            read_events(log_with(tmp_path / name, *body))
    ok = [entry(0, "step", count=60, step=60), entry(1, "reset", step=60)]
    assert [e.step for e in read_events(log_with(tmp_path / "ok", *ok)).entries] == [60, 60]


@pytest.mark.parametrize(
    "line",
    [
        entry(0, "reset", extra=1),
        entry(0, "observation"),
        entry(0, "observation", data={"text": "a"}, count=1),
        entry(0, "step"),
        entry(0, "end", reason="done"),
        b'{"step":0,"t":0,"kind":"reset"}',
    ],
)
def test_fields_a_kind_does_not_define_are_errors(tmp_path: Path, line: bytes) -> None:
    with pytest.raises(EventLogError, match="missing fields"):
        read_events(log_with(tmp_path, line))


@pytest.mark.parametrize(
    "data",
    [
        {},
        {"text": "a", "base64": "YQ=="},
        {"text": 1},
        {"text": None},
        {"text": "a", "extra": 1},
        {"base64": 1},
        {"base64": "YQ"},  # padding missing
        {"base64": "YQ==\n"},
        {"base64": "Y Q=="},
        {"base64": "\u0661٢٣٤"},
        {"base64": "YQ=="},  # decodes to UTF-8, so it belongs in text
        {"base64": base64.b64encode(b"\xff" * BIG).decode()},
        {"text": "a" * BIG},
        {"blob": HEX},
        {"blob": "sha256:" + HEX},  # no size
        {"size": 5},
        {"blob": "sha256:" + HEX, "size": BIG, "text": "x"},
        {"blob": "sha256:" + HEX.upper(), "size": BIG},
        {"blob": "sha256:" + HEX[:-1], "size": BIG},
        {"blob": "sha256:" + HEX + "\n", "size": BIG},
        {"blob": "sha256:" + "\u0660" * 64, "size": BIG},
        {"blob": "sha1:" + HEX, "size": BIG},
        {"blob": 5, "size": BIG},
        {"blob": "sha256:" + HEX, "size": LIMIT},  # small: belongs inline
        {"blob": "sha256:" + HEX, "size": True},
        {"blob": "sha256:" + HEX, "size": -1},
        {"blob": "sha256:" + HEX, "size": 2**53},
        {"blob": "sha256:" + HEX, "size": 2.0},
        "text",
        None,
        ["text"],
    ],
)
def test_bad_payloads_are_errors(tmp_path: Path, data: Any) -> None:
    with pytest.raises(EventLogError, match="line 2"):
        read_events(log_with(tmp_path, obs(data)))


def test_a_non_canonical_base64_is_an_error_but_the_canonical_form_reads(tmp_path: Path) -> None:
    # "/w==" is b"\xff". "/x==" decodes to the same byte with stray bits set.
    ok = obs({"base64": "/w=="})
    assert read_events(log_with(tmp_path / "a", ok)).entries[0].data == b"\xff"
    with pytest.raises(EventLogError, match="canonical"):
        read_events(log_with(tmp_path / "b", obs({"base64": "/x=="})))


def test_a_base64_that_is_valid_utf8_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(EventLogError, match="belongs in text"):
        read_events(log_with(tmp_path, obs({"base64": "YQ=="})))


def test_a_lone_surrogate_in_text_is_an_error(tmp_path: Path) -> None:
    # json.loads accepts the escape \ud800, but the string cannot be encoded back to bytes.
    line = b'{"seq":0,"step":0,"t":0,"kind":"observation","data":{"text":"\\ud800"}}'
    with pytest.raises(EventLogError, match="not valid Unicode"):
        read_events(log_with(tmp_path, line))


def test_a_lone_surrogate_in_a_reason_or_message_is_an_error(tmp_path: Path) -> None:
    actions = entry(0, "actions", data=[{"text": "a"}])
    result = (
        b'{"seq":1,"step":0,"t":0,"kind":"results",'
        b'"results":[{"status":"refused","reason":"\\ud800"}]}'
    )
    with pytest.raises(EventLogError, match="not valid Unicode"):
        read_events(log_with(tmp_path / "a", actions, result))
    end = b'{"seq":0,"step":0,"t":0,"kind":"end","reason":"done","message":"\\ud800"}'
    with pytest.raises(EventLogError, match="not valid Unicode"):
        read_events(log_with(tmp_path / "b", end))


@pytest.mark.parametrize(
    "results",
    [
        "x",
        [1],
        [{}],
        [{"status": "accepted", "reason": None}],
        [{"status": "accepted", "reason": "x"}],
        [{"status": "refused"}],
        [{"status": "refused", "reason": 3}],
        [{"status": "refused", "reason": "x", "extra": 1}],
        [{"status": "maybe"}],
        [{"status": None}],
    ],
)
def test_bad_results_are_errors(tmp_path: Path, results: Any) -> None:
    actions = entry(0, "actions", data=[{"text": "a"}])
    with pytest.raises(EventLogError, match="line 3"):
        read_events(log_with(tmp_path, actions, entry(1, "results", results=results)))


@pytest.mark.parametrize(
    "fields",
    [
        {"reason": "finished", "message": None},
        {"reason": 1, "message": None},
        {"reason": ["done"], "message": None},
        {"reason": "done", "message": 5},
    ],
)
def test_bad_end_entries_are_errors(tmp_path: Path, fields: dict[str, Any]) -> None:
    with pytest.raises(EventLogError, match="line 2"):
        read_events(log_with(tmp_path, entry(0, "end", **fields)))


@pytest.mark.parametrize("count", [-1, 1.0, True, "1", None, 2**53])
def test_bad_step_counts_are_errors(tmp_path: Path, count: Any) -> None:
    with pytest.raises(EventLogError, match="line 2"):
        read_events(log_with(tmp_path, entry(0, "step", count=count)))


def test_actions_data_and_results_must_be_lists(tmp_path: Path) -> None:
    with pytest.raises(EventLogError, match="list of payloads"):
        read_events(log_with(tmp_path / "a", entry(0, "actions", data={"text": "a"})))
    with pytest.raises(EventLogError, match="results must be a list"):
        read_events(
            log_with(tmp_path / "b", entry(0, "actions", data=[]), entry(1, "results", results={}))
        )


def test_an_entry_after_end_is_an_error(tmp_path: Path) -> None:
    folder = log_with(tmp_path, entry(0, "end", reason="done", message=None), entry(1))
    with pytest.raises(EventLogError, match="line 3: an entry after end"):
        read_events(folder)


def test_a_bad_complete_line_before_a_torn_tail_is_still_an_error(tmp_path: Path) -> None:
    folder = log_with(tmp_path, b"oops")
    with (folder / "events.jsonl").open("ab") as handle:
        handle.write(b'{"seq":')
    with pytest.raises(EventLogError, match="line 2"):
        read_events(folder)


def test_line_separator_characters_inside_a_line_do_not_split_it(tmp_path: Path) -> None:
    folder = tmp_path / RUN
    folder.mkdir()
    payload = "a\u2028b\u0085c\u000bd\u000ce\u001cf".encode()
    with EventLogWriter(folder) as log:
        log.observation(payload)
    assert read_events(folder).entries[0].data == payload


def test_blob_checks(tmp_path: Path) -> None:
    big = b"q" * BIG
    digest = hashlib.sha256(big).hexdigest()
    line = obs({"blob": f"sha256:{digest}", "size": len(big)})
    folder = log_with(tmp_path, line)
    with pytest.raises(EventLogError, match="is missing"):
        read_events(folder)
    (folder / "blobs").mkdir()
    (folder / "blobs" / digest).write_bytes(big[:-1])
    with pytest.raises(EventLogError, match="the entry says"):
        read_events(folder)
    (folder / "blobs" / digest).write_bytes(b"r" * len(big))
    with pytest.raises(EventLogError, match="SHA-256 does not match"):
        read_events(folder)
    (folder / "blobs" / digest).write_bytes(big)
    assert read_events(folder).entries[0].data == big


def test_a_blob_size_that_lies_is_an_error_even_when_the_hash_matches(tmp_path: Path) -> None:
    big = b"q" * (BIG + 4)
    digest = hashlib.sha256(big).hexdigest()
    folder = log_with(tmp_path, obs({"blob": f"sha256:{digest}", "size": len(big) + 1}))
    (folder / "blobs").mkdir()
    (folder / "blobs" / digest).write_bytes(big)
    with pytest.raises(EventLogError, match="the entry says"):
        read_events(folder)


# --- the writer refuses what would not read back ---


def make_writer(tmp_path: Path) -> tuple[EventLogWriter, Path]:
    folder = tmp_path / RUN
    folder.mkdir()
    return EventLogWriter(folder), folder


def test_refused_writer_calls_leave_the_log_unchanged(tmp_path: Path) -> None:
    real_log, folder = make_writer(tmp_path)
    log: Any = real_log
    result: Any = ActionResult
    log.actions([b"a"])
    before = (folder / "events.jsonl").read_bytes()
    bad: list[Any] = [
        lambda: log.observation("text"),
        lambda: log.observation(None),
        lambda: log.actions([b"ok", "bad"]),
        lambda: log.actions([b"x" * BIG, 5]),
        lambda: log.results([result("accepted", "why")]),
        lambda: log.results([result("refused", LONE)]),
        lambda: log.results([result("refused", 5)]),
        lambda: log.results([result("maybe")]),
        lambda: log.step(-1),
        lambda: log.step(True),
        lambda: log.step(1.0),
        lambda: log.step(2**53),
        lambda: log.end("finished"),
        lambda: log.end("done", LONE),
        lambda: log.end("done", 5),
    ]
    for call in bad:
        with pytest.raises(EventLogError):
            call()
    assert (folder / "events.jsonl").read_bytes() == before
    assert not (folder / "blobs").exists()
    real_log.close()


def test_the_step_total_cannot_pass_the_integer_limit(tmp_path: Path) -> None:
    log, _ = make_writer(tmp_path)
    log.step(2**53 - 1)
    with pytest.raises(EventLogError, match="would pass"):
        log.step(1)
    log.step(0)
    log.close()


def test_a_bad_clock_is_an_error_and_writes_nothing(tmp_path: Path) -> None:
    folder = tmp_path / RUN
    folder.mkdir()
    values = iter([10.0, 5.0, float("inf"), float("nan"), 10.0 + 2.0**53, 11.0])
    log = EventLogWriter(folder, clock=lambda: next(values))
    before = (folder / "events.jsonl").read_bytes()
    for _ in range(4):
        with pytest.raises(EventLogError, match="elapsed time"):
            log.reset()
    assert (folder / "events.jsonl").read_bytes() == before
    log.reset()
    assert read_events(folder).entries[0].t == 1.0
    log.close()


def test_a_failed_write_closes_the_writer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    log, _ = make_writer(tmp_path)
    assert log._handle is not None

    def boom(_data: bytes) -> int:
        raise OSError("disk full")

    monkeypatch.setattr(log._handle, "write", boom)
    with pytest.raises(OSError, match="disk full"):
        log.reset()
    with pytest.raises(EventLogError, match="closed"):
        log.reset()


def test_the_writer_accepts_a_bytearray(tmp_path: Path) -> None:
    log, folder = make_writer(tmp_path)
    loose: Any = log
    loose.observation(bytearray(b"abc"))
    log.close()
    assert read_events(folder).entries[0].data == b"abc"


def test_every_line_ends_in_one_newline_and_has_no_raw_control_bytes(tmp_path: Path) -> None:
    log, folder = make_writer(tmp_path)
    log.observation(b"a\nb\r\nc\x00\x1f\x7f")
    log.close()
    raw = (folder / "events.jsonl").read_bytes()
    assert raw.count(b"\n") == 2
    assert b"\r" not in raw
    assert raw.endswith(b"\n")


def test_a_clock_that_has_not_moved_gives_t_of_zero(tmp_path: Path) -> None:
    folder = tmp_path / RUN
    folder.mkdir()
    with EventLogWriter(folder, clock=lambda: 7.0) as log:
        log.reset()
    assert read_events(folder).entries[0].t == 0.0


def test_t_at_the_integer_limit_is_accepted(tmp_path: Path) -> None:
    line = b'{"seq":0,"step":0,"t":9007199254740991,"kind":"reset"}'
    assert read_events(log_with(tmp_path, line)).entries[0].t == float(2**53 - 1)


@pytest.mark.parametrize("encoded", ["YQ==\n", "Y Q==", "YQ=", "Y*==", "Y_8=", "=YQ="])
def test_base64_outside_the_standard_alphabet_is_not_valid_base64(
    tmp_path: Path, encoded: str
) -> None:
    with pytest.raises(EventLogError, match="not valid standard base64"):
        read_events(log_with(tmp_path, obs({"base64": encoded})))


def test_a_blob_at_exactly_the_limit_is_refused(tmp_path: Path) -> None:
    line = obs({"blob": "sha256:" + HEX, "size": LIMIT})
    with pytest.raises(EventLogError, match="belongs inline"):
        read_events(log_with(tmp_path, line))


def test_a_writer_t_at_the_integer_limit_reads_back(tmp_path: Path) -> None:
    folder = tmp_path / RUN
    folder.mkdir()
    values = iter([0.0, float(2**53 - 1)])
    with EventLogWriter(folder, clock=lambda: next(values)) as log:
        log.reset()
    assert read_events(folder).entries[0].t == float(2**53 - 1)


def test_the_step_error_says_what_was_expected(tmp_path: Path) -> None:
    body = [entry(0, "step", count=60, step=60), entry(1, "step", count=5, step=64)]
    with pytest.raises(EventLogError, match="step is 64, expected 65"):
        read_events(log_with(tmp_path, *body))


def test_the_reader_refuses_results_that_do_not_match_the_actions_before_them(
    tmp_path: Path,
) -> None:
    two = entry(0, "actions", data=[{"text": "a"}, {"text": "b"}])

    def res(n: int, count: int) -> bytes:
        return entry(n, "results", results=[{"status": "accepted"}] * count)

    cases = {
        "alone": ([res(0, 1)], "line 2: results must directly follow"),
        "after_reset": ([entry(0), res(1, 0)], "line 3: results must directly follow"),
        "short": ([two, res(1, 1)], "line 3: 1 results for 2 actions"),
        "long": ([two, res(1, 3)], "line 3: 3 results for 2 actions"),
        "twice": ([two, res(1, 2), res(2, 2)], "line 4: results must directly follow"),
        "gap": ([two, entry(1), res(2, 2)], "line 4: results must directly follow"),
    }
    for name, (body, message) in cases.items():
        with pytest.raises(EventLogError, match=message):
            read_events(log_with(tmp_path / name, *body))
    ok = [two, res(1, 2), entry(2, "actions", data=[]), res(3, 0)]
    assert len(read_events(log_with(tmp_path / "ok", *ok)).entries) == 4


def test_the_reader_refuses_a_folder_that_is_not_a_run_id(tmp_path: Path) -> None:
    for name in ("notarun", "20261128-213455-3FA9C2", "\u0662" + RUN[1:]):
        folder = tmp_path / name
        folder.mkdir()
        header = json.dumps({"format": "bulwark-events/1", "run": name}).encode() + b"\n"
        (folder / "events.jsonl").write_bytes(header)
        with pytest.raises(EventLogError, match="is not a run id"):
            read_events(folder)
    wrong = tmp_path / RUN
    wrong.mkdir()
    header = json.dumps({"format": "bulwark-events/1", "run": 5}).encode() + b"\n"
    (wrong / "events.jsonl").write_bytes(header)
    with pytest.raises(EventLogError, match="is not a run id"):
        read_events(wrong)
