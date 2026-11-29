"""Event log version 2: the scores and the outcome in the end entry, and version 1 still reads.

Decision 0007 sets the rules these tests check.
"""

import json
import math
from pathlib import Path
from typing import Any

import pytest

from bulwark_core.events import (
    KNOWN_EVENTS_VERSIONS,
    Direction,
    EventLogError,
    EventLogWriter,
    Outcome,
    Score,
    check_score_value,
    check_scores,
    read_events,
)

RUN = "20261129-120000-abc123"
WAVES = Score("waves", Direction.HIGHER, 3)
TIME = Score("time", Direction.LOWER, 12.5)


def folder_for(tmp_path: Path) -> Path:
    folder = tmp_path / RUN
    folder.mkdir()
    return folder


def end_line(folder: Path) -> dict[str, Any]:
    last = (folder / "events.jsonl").read_bytes().split(b"\n")[-2]
    value: dict[str, Any] = json.loads(last)
    return value


def write_log(folder: Path, version: int, end: dict[str, Any]) -> None:
    """Write a log by hand: a header of this version, a reset entry, then this end entry."""
    header = {"format": f"bulwark-events/{version}", "run": RUN}
    base = {"seq": 1, "step": 0, "t": 0.0, "kind": "end"}
    lines = [header, {"seq": 0, "step": 0, "t": 0.0, "kind": "reset"}, {**base, **end}]
    text = "".join(json.dumps(line) + "\n" for line in lines)
    (folder / "events.jsonl").write_bytes(text.encode())


SCORE_JSON = [{"name": "waves", "direction": "higher", "value": 3}]


# ---- writing ----


def test_the_writer_writes_version_2() -> None:
    assert KNOWN_EVENTS_VERSIONS == (1, 2)


def test_a_done_end_holds_the_scores_and_the_outcome(tmp_path: Path) -> None:
    folder = folder_for(tmp_path)
    with EventLogWriter(folder, clock=lambda: 0.0) as log:
        log.end("done", None, scores=[WAVES, TIME], outcome=Outcome.LOSS)
    header = json.loads((folder / "events.jsonl").read_bytes().split(b"\n")[0])
    assert header["format"] == "bulwark-events/2"
    assert end_line(folder) == {
        "seq": 0,
        "step": 0,
        "t": 0.0,
        "kind": "end",
        "reason": "done",
        "message": None,
        "scores": [
            {"name": "waves", "direction": "higher", "value": 3},
            {"name": "time", "direction": "lower", "value": 12.5},
        ],
        "outcome": "loss",
    }
    log_read = read_events(folder)
    assert log_read.version == 2
    end = log_read.entries[-1]
    assert end.scores == (WAVES, TIME)
    assert end.outcome is Outcome.LOSS


@pytest.mark.parametrize("outcome", [Outcome.WIN, Outcome.LOSS, None])
def test_a_done_end_reads_back_each_outcome(tmp_path: Path, outcome: Outcome | None) -> None:
    folder = folder_for(tmp_path)
    with EventLogWriter(folder) as log:
        log.end("done", scores=[WAVES], outcome=outcome)
    assert end_line(folder)["outcome"] == (None if outcome is None else outcome.value)
    assert read_events(folder).entries[-1].outcome is outcome


def test_a_stopped_end_holds_the_scores_and_no_outcome(tmp_path: Path) -> None:
    folder = folder_for(tmp_path)
    with EventLogWriter(folder) as log:
        log.end("stopped", "limit", scores=[WAVES])
    line = end_line(folder)
    assert "outcome" not in line
    assert line["scores"] == SCORE_JSON
    end = read_events(folder).entries[-1]
    assert (end.reason, end.scores, end.outcome) == ("stopped", (WAVES,), None)


def test_an_error_end_holds_neither(tmp_path: Path) -> None:
    folder = folder_for(tmp_path)
    with EventLogWriter(folder) as log:
        log.end("error", "boom")
    line = end_line(folder)
    assert "scores" not in line
    assert "outcome" not in line
    end = read_events(folder).entries[-1]
    assert (end.scores, end.outcome) == (None, None)


@pytest.mark.parametrize(
    ("reason", "kwargs", "message"),
    [
        ("done", {}, "a done end must hold the run's scores"),
        ("stopped", {}, "a stopped end must hold the run's scores"),
        ("stopped", {"scores": [WAVES], "outcome": Outcome.WIN}, "stopped end holds no outcome"),
        ("error", {"scores": [WAVES]}, "error end holds no scores and no outcome"),
        ("error", {"outcome": Outcome.WIN}, "error end holds no scores and no outcome"),
        ("done", {"scores": [WAVES], "outcome": "win"}, "outcome must be an Outcome or None, got"),
        ("done", {"scores": []}, "at least one score"),
    ],
)
def test_an_end_that_breaks_its_reasons_rules_is_refused_and_writes_nothing(
    tmp_path: Path, reason: str, kwargs: dict[str, Any], message: str
) -> None:
    folder = folder_for(tmp_path)
    log = EventLogWriter(folder)
    before = (folder / "events.jsonl").read_bytes()
    with pytest.raises(EventLogError, match=message):
        log.end(reason, **kwargs)
    assert (folder / "events.jsonl").read_bytes() == before
    log.end("done", scores=[WAVES])  # the refused call left the writer open
    assert read_events(folder).complete


# ---- checking scores ----


@pytest.mark.parametrize(
    ("scores", "message"),
    [
        ("waves", "must be a list of Score"),
        (b"waves", "must be a list of Score"),
        (5, "must be a list of Score"),
        ([], "at least one score"),
        ([("waves", "higher", 3)], "each score must be a Score"),
        ([Score("", Direction.HIGHER, 1)], "non-empty string"),
        ([Score(5, Direction.HIGHER, 1)], "non-empty string"),  # type: ignore[arg-type]
        ([Score("a\ud800", Direction.HIGHER, 1)], "not valid Unicode"),
        ([WAVES, Score("waves", Direction.LOWER, 1)], "two scores are named 'waves'"),
        ([Score("a", "higher", 1)], "direction must be a Direction"),  # type: ignore[arg-type]
    ],
)
def test_check_scores_refuses_what_the_log_cannot_hold(scores: Any, message: str) -> None:
    with pytest.raises(EventLogError, match=message):
        check_scores(scores)


def test_check_scores_returns_a_tuple_in_order() -> None:
    assert check_scores([WAVES, TIME]) == (WAVES, TIME)


@pytest.mark.parametrize("value", [0, -3, 2**53 - 1, -(2**53 - 1), 0.0, -1.5, 1e300, math.ulp(0.0)])
def test_a_score_value_the_log_reads_back_the_same_is_allowed(value: int | float) -> None:
    assert check_score_value(value, "x") == value


@pytest.mark.parametrize(
    ("value", "message"),
    [
        (True, "must be a number"),
        ("3", "must be a number"),
        (None, "must be a number"),
        (2**53, r"within 2\^53 - 1$"),
        (-(2**53), r"within 2\^53 - 1$"),
        (math.inf, "finite"),
        (-math.inf, "finite"),
        (math.nan, "finite"),
    ],
)
def test_a_score_value_the_log_cannot_hold_is_refused(value: object, message: str) -> None:
    with pytest.raises(EventLogError, match=rf"score 'x': .*{message}"):
        check_score_value(value, "x")


# ---- reading ----


def test_a_version_1_log_still_reads_with_no_scores(tmp_path: Path) -> None:
    folder = folder_for(tmp_path)
    write_log(folder, 1, {"reason": "done", "message": None})
    log = read_events(folder)
    assert log.version == 1
    assert log.complete
    end = log.entries[-1]
    assert (end.reason, end.scores, end.outcome) == ("done", None, None)


@pytest.mark.parametrize(
    "extra",
    [{"scores": SCORE_JSON}, {"outcome": None}, {"scores": SCORE_JSON, "outcome": "win"}],
)
def test_a_version_1_end_with_version_2_fields_is_refused(
    tmp_path: Path, extra: dict[str, Any]
) -> None:
    folder = folder_for(tmp_path)
    write_log(folder, 1, {"reason": "done", "message": None, **extra})
    with pytest.raises(EventLogError, match="unknown"):
        read_events(folder)


@pytest.mark.parametrize(
    "end",
    [
        {"reason": "done", "message": None, "scores": SCORE_JSON, "outcome": "win"},
        {"reason": "done", "message": None, "scores": SCORE_JSON, "outcome": None},
        {"reason": "stopped", "message": "m", "scores": SCORE_JSON},
        {"reason": "error", "message": "m"},
    ],
)
def test_a_version_2_end_with_its_reasons_fields_reads(tmp_path: Path, end: dict[str, Any]) -> None:
    folder = folder_for(tmp_path)
    write_log(folder, 2, end)
    assert read_events(folder).complete


@pytest.mark.parametrize(
    ("end", "message"),
    [
        ({"reason": "done", "message": None}, "missing fields"),
        (
            {"reason": "done", "message": None, "scores": SCORE_JSON},
            r"missing fields \['outcome'\]",
        ),
        ({"reason": "stopped", "message": None}, r"missing fields \['scores'\]"),
        (
            {"reason": "stopped", "message": None, "scores": SCORE_JSON, "outcome": None},
            r"unknown \['outcome'\]",
        ),
        ({"reason": "error", "message": None, "scores": SCORE_JSON}, r"unknown \['scores'\]"),
        ({"reason": "error", "message": None, "outcome": None}, r"unknown \['outcome'\]"),
        ({"reason": "finished", "message": None}, "end reason must be one of"),
        ({"reason": 1, "message": None}, "end reason must be one of"),
        ({"message": None}, "end reason must be one of"),
    ],
)
def test_a_version_2_end_that_breaks_its_reasons_fields_is_refused(
    tmp_path: Path, end: dict[str, Any], message: str
) -> None:
    folder = folder_for(tmp_path)
    write_log(folder, 2, end)
    with pytest.raises(EventLogError, match=rf"line 3: .*{message}"):
        read_events(folder)


def done(scores: Any, outcome: Any = None) -> dict[str, Any]:
    return {"reason": "done", "message": None, "scores": scores, "outcome": outcome}


@pytest.mark.parametrize(
    ("end", "message"),
    [
        (done({"name": "waves"}), "scores must be a list"),
        (done([]), "at least one score"),
        (done(["waves"]), "a score holds exactly name, direction and value"),
        (done([{"name": "waves", "direction": "higher"}]), "holds exactly name, direction"),
        (done([{**SCORE_JSON[0], "unit": "w"}]), "holds exactly name, direction"),
        (done([{"name": "", "direction": "higher", "value": 1}]), "non-empty string"),
        (done([{"name": 3, "direction": "higher", "value": 1}]), "non-empty string"),
        (done([{"name": "w", "direction": "up", "value": 1}]), "direction must be higher or lower"),
        (done([{"name": "w", "direction": None, "value": 1}]), "direction must be higher or lower"),
        (done([{"name": "w", "direction": "higher", "value": "1"}]), "must be a number"),
        (done([{"name": "w", "direction": "higher", "value": True}]), "must be a number"),
        (done([{"name": "w", "direction": "higher", "value": 2**53}]), r"within 2\^53 - 1$"),
        (done(SCORE_JSON * 2), "two scores are named 'waves'"),
        (done(SCORE_JSON, "draw"), "outcome must be win, loss or null"),
        (done(SCORE_JSON, 1), "outcome must be win, loss or null"),
        (done(SCORE_JSON, "WIN"), "outcome must be win, loss or null"),
    ],
)
def test_a_version_2_end_with_bad_scores_or_outcome_is_refused(
    tmp_path: Path, end: dict[str, Any], message: str
) -> None:
    folder = folder_for(tmp_path)
    write_log(folder, 2, end)
    with pytest.raises(EventLogError, match=rf"line 3: .*{message}"):
        read_events(folder)


def test_a_score_value_reads_back_as_the_same_number(tmp_path: Path) -> None:
    folder = folder_for(tmp_path)
    values: list[int | float] = [0, -7, 2**53 - 1, 0.1, 2875.0, -1e-300]
    scores = [Score(f"s{i}", Direction.HIGHER, v) for i, v in enumerate(values)]
    with EventLogWriter(folder) as log:
        log.end("stopped", scores=scores)
    read = read_events(folder).entries[-1].scores
    assert read is not None
    assert [s.value for s in read] == values
    assert [type(s.value) for s in read] == [type(v) for v in values]


def test_an_empty_log_has_no_version(tmp_path: Path) -> None:
    folder = folder_for(tmp_path)
    (folder / "events.jsonl").write_bytes(b"")
    assert read_events(folder).version is None
