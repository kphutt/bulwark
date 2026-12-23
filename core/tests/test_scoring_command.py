"""The command that compares two run folders, `python -m bulwark_core.scoring <a> <b>`."""

import runpy
import shutil
from collections.abc import Sequence
from pathlib import Path

import pytest

from bulwark_core import scoring
from bulwark_core.adapter import Capabilities, Seeded
from bulwark_core.events import EventLogWriter, Outcome, Score
from bulwark_core.runs import Distribution, start_run
from bulwark_core.scoring import Direction, main

A, B = "20261222-120000-00000a", "20261222-120000-00000b"
WIN, LOSS = Outcome.WIN, Outcome.LOSS
TIE = "tie: the outcome and every score are equal"


def scores(kills: float, time: float) -> list[Score]:
    return [Score("kills", Direction.HIGHER, kills), Score("time", Direction.LOWER, time)]


def make_run(
    runs_dir: Path,
    run: str,
    *,
    outcome: Outcome | None = None,
    results: Sequence[Score] | None = None,
    map: str = "map-a",
    end: str | None = "done",
) -> Path:
    """Write a run folder whose log holds a reset, and an end entry unless `end` is None."""
    folder, _ = start_run(
        runs_dir,
        run=run,
        game="fake",
        pack=Distribution("bulwark-fake", "1.0"),
        core=Distribution("bulwark-core", "0.1.0"),
        map=map,
        seed=1,
        settings={},
        capabilities=Capabilities(can_pause=True, fixed_step=True, seeded=Seeded.YES),
        commit="0123456789abcdef0123456789abcdef01234567",
        diff=b"",
    )
    with EventLogWriter(folder) as log:
        log.reset()
        if end == "error":
            log.end("error", "boom")
        elif end is not None:
            log.end(end, scores=results or scores(1, 10), outcome=outcome)
    return folder


def compared(capsys: pytest.CaptureFixture[str], a: Path, b: Path) -> list[str]:
    """Run the command on two folders it can compare, and return the lines it prints."""
    code = main([str(a), str(b)])
    out, err = capsys.readouterr()
    assert (code, err) == (0, "")
    return out.splitlines()


def refused(capsys: pytest.CaptureFixture[str], a: Path, b: Path) -> str:
    """Run the command on two folders it cannot compare, and return its one error line."""
    code = main([str(a), str(b)])
    out, err = capsys.readouterr()
    assert (code, out) == (1, "")
    assert err.startswith("error: ")
    assert err.index("\n") == len(err) - 1, "the error must be one line"
    return err


# ---- runs it can compare ----


def test_a_win_beats_a_loss_with_better_scores(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    a = make_run(tmp_path, A, outcome=LOSS, results=scores(9, 1.5))
    b = make_run(tmp_path, B, outcome=WIN, results=scores(1, 10))
    assert compared(capsys, a, b) == [
        f"a: {A}, map 'map-a', outcome loss, scores 'kills' 9, 'time' 1.5",
        f"b: {B}, map 'map-a', outcome win, scores 'kills' 1, 'time' 10",
        f"better: b, {B}, decided by outcome",
    ]


def test_the_first_score_that_differs_decides(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    a = make_run(tmp_path, A, results=scores(2, 10))
    b = make_run(tmp_path, B, results=scores(1, 5))
    assert compared(capsys, a, b) == [
        f"a: {A}, map 'map-a', outcome none, scores 'kills' 2, 'time' 10",
        f"b: {B}, map 'map-a', outcome none, scores 'kills' 1, 'time' 5",
        f"better: a, {A}, decided by score 'kills', higher is better",
    ]


def test_a_lower_score_can_decide(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    a = make_run(tmp_path, A, results=scores(1, 10))
    b = make_run(tmp_path, B, results=scores(1, 5))
    verdict = compared(capsys, a, b)[2]
    assert verdict == f"better: b, {B}, decided by score 'time', lower is better"


def test_equal_runs_tie(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    a = make_run(tmp_path, A, outcome=WIN)
    b = make_run(tmp_path, B, outcome=WIN)
    assert compared(capsys, a, b) == [
        f"a: {A}, map 'map-a', outcome win, scores 'kills' 1, 'time' 10",
        f"b: {B}, map 'map-a', outcome win, scores 'kills' 1, 'time' 10",
        TIE,
    ]


def test_a_stopped_run_has_no_outcome(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    a = make_run(tmp_path, A, end="stopped")
    b = make_run(tmp_path, B, outcome=LOSS)
    lines = compared(capsys, a, b)
    assert "outcome none" in lines[0]
    assert lines[2] == f"better: a, {A}, decided by outcome"


def test_the_same_folder_twice_ties(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    a = make_run(tmp_path, A)
    line_a, line_b, verdict = compared(capsys, a, a)
    assert line_a.removeprefix("a: ") == line_b.removeprefix("b: ")
    assert verdict == TIE


def test_two_folders_with_one_name_are_told_apart_by_a_and_b(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    a = make_run(tmp_path / "one", A, results=scores(1, 10))
    b = make_run(tmp_path / "two", A, results=scores(2, 10))
    lines = compared(capsys, a, b)
    assert lines[0].startswith(f"a: {A}, ")
    assert lines[1].startswith(f"b: {A}, ")
    assert lines[2].startswith(f"better: b, {A}, ")


def test_dot_names_the_current_run_folder(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    a = make_run(tmp_path, A)
    b = make_run(tmp_path, B)
    monkeypatch.chdir(a)
    assert compared(capsys, Path("."), b)[0].startswith(f"a: {A}, ")
    assert compared(capsys, b, Path("."))[1].startswith(f"b: {A}, ")


def test_names_from_the_run_cannot_break_or_fake_a_line(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    map_name = "m\u00e9\nbetter: a\x1b[2K\u202e', outcome win"
    name = "k\r\u65e5"
    a = make_run(tmp_path, A, map=map_name, results=[Score(name, Direction.HIGHER, 1)])
    b = make_run(tmp_path, B, map=map_name, results=[Score(name, Direction.HIGHER, 2)])
    shown = r'''"m\xe9\nbetter: a\x1b[2K\u202e', outcome win"'''
    assert compared(capsys, a, b) == [
        rf"a: {A}, map {shown}, outcome none, scores 'k\r\u65e5' 1",
        rf"b: {B}, map {shown}, outcome none, scores 'k\r\u65e5' 2",
        rf"better: b, {B}, decided by score 'k\r\u65e5', higher is better",
    ]


# ---- runs it cannot compare ----


def test_runs_on_different_maps_are_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    a = make_run(tmp_path, A, map="map-a")
    b = make_run(tmp_path, B, map="map-b")
    message = "error: the runs have a different map: 'map-a' and 'map-b'\n"
    assert refused(capsys, a, b) == message


def test_different_score_names_are_shown_escaped(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    a = make_run(tmp_path, A, results=[Score("a 'b'\\~\x7f\x1f\nc", Direction.HIGHER, 1)])
    b = make_run(tmp_path, B, results=[Score("\u00e9", Direction.LOWER, 1)])
    listed = r"a 'b'\~\x7f\x1f\nc (higher) and \xe9 (lower)"
    message = f"error: the runs have a different list of scores: {listed}\n"
    assert refused(capsys, a, b) == message


@pytest.mark.parametrize("name", ["missing", "empty", "file"])
@pytest.mark.parametrize("bad_first", [True, False])
def test_what_is_not_a_run_folder_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], name: str, bad_first: bool
) -> None:
    good = make_run(tmp_path, A)
    (tmp_path / "empty").mkdir()
    (tmp_path / "file").write_text("not a folder", encoding="utf-8")
    bad = tmp_path / name
    error = refused(capsys, bad, good) if bad_first else refused(capsys, good, bad)
    assert name in error


@pytest.mark.parametrize(
    ("end", "message"), [(None, "its log has no end entry"), ("error", "it ended with an error")]
)
def test_a_run_with_no_scores_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], end: str | None, message: str
) -> None:
    a = make_run(tmp_path, A)
    b = make_run(tmp_path, B, end=end)
    assert refused(capsys, a, b) == f"error: run {B} has no scores: {message}\n"


@pytest.mark.parametrize("file", ["run.json", "events.jsonl"])
def test_a_damaged_file_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], file: str
) -> None:
    a = make_run(tmp_path, A)
    b = make_run(tmp_path, B)
    (b / file).write_bytes(b"\xff{\n")
    error = refused(capsys, a, b)
    assert file in error
    assert "not valid JSON" in error


def test_a_missing_event_log_is_refused(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    a = make_run(tmp_path, A)
    b = make_run(tmp_path, B)
    (b / "events.jsonl").unlink()
    assert "no event log" in refused(capsys, a, b)


def test_a_file_that_cannot_be_opened_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    a = make_run(tmp_path, A)
    b = make_run(tmp_path, B)
    (b / "events.jsonl").unlink()
    (b / "events.jsonl").mkdir()  # reading a folder as a file raises an OSError
    assert "events.jsonl" in refused(capsys, a, b)


def test_a_renamed_run_folder_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    a = make_run(tmp_path, A)
    renamed = tmp_path / "copi\u00e9"
    shutil.copytree(a, renamed)
    error = refused(capsys, a, renamed)
    assert "does not match folder" in error
    assert r"copi\xe9" in error
    assert error.isascii()


# ---- the command line ----


@pytest.mark.parametrize("argv", [[], ["a"], ["a", "b", "c"], ["--what", "a", "b"]])
def test_wrong_arguments_exit_2_with_the_usage(
    capsys: pytest.CaptureFixture[str], argv: list[str]
) -> None:
    with pytest.raises(SystemExit) as stopped:
        main(argv)
    assert stopped.value.code == 2
    out, err = capsys.readouterr()
    assert out == ""
    assert err.startswith("usage: python -m bulwark_core.scoring [-h] a b\n")


def test_help_says_what_the_command_does(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("COLUMNS", "100")
    with pytest.raises(SystemExit) as stopped:
        main(["--help"])
    assert stopped.value.code == 0
    lines = [" ".join(line.split()) for line in capsys.readouterr().out.splitlines()]
    assert "Compare two run folders, on the outcome first and then on each score." in lines
    assert "a a run folder" in lines
    assert "b the run folder to compare it with" in lines


@pytest.mark.parametrize(("second", "code"), [(B, 0), ("missing", 1)])
def test_running_the_module_exits_with_mains_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, second: str, code: int
) -> None:
    a = make_run(tmp_path, A)
    make_run(tmp_path, B)
    monkeypatch.setattr("sys.argv", ["scoring", str(a), str(tmp_path / second)])
    with pytest.raises(SystemExit) as stopped:
        runpy.run_path(scoring.__file__, run_name="__main__")
    assert stopped.value.code == code
