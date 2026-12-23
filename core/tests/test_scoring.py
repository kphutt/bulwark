"""Scores and comparing runs (decision 0007), on run folders written by hand and by the loop."""

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest

from bulwark_core.adapter import ActionResult, Capabilities, ResetResult, Seeded, StepResult
from bulwark_core.events import EventLogError, EventLogWriter, Outcome
from bulwark_core.lookup import FoundAdapter
from bulwark_core.loop import LoopSettings, Recording, run_episode
from bulwark_core.runs import Distribution, start_run
from bulwark_core.scoring import (
    OUTCOME_RANK,
    Comparison,
    ComparisonError,
    Direction,
    RunScores,
    Score,
    Scorer,
    ScoreSpec,
    check_specs,
    compare_runs,
    read_scores,
    score_observation,
)

COMMIT = "0123456789abcdef0123456789abcdef01234567"
CAPABILITIES = Capabilities(can_pause=True, fixed_step=True, seeded=Seeded.YES)
HIGHER, LOWER = Direction.HIGHER, Direction.LOWER
SPECS = (ScoreSpec("kills", HIGHER), ScoreSpec("time", LOWER))

_counter = iter(range(100_000))


def new_id() -> str:
    return f"20261129-120000-{next(_counter):06x}"


def make_run(
    runs_dir: Path,
    *,
    reason: str = "done",
    outcome: Outcome | None = None,
    values: Sequence[int | float] = (1, 10),
    specs: Sequence[ScoreSpec] = SPECS,
    game: str = "fake",
    map: str = "map-a",
    version_1: bool = False,
    end: bool = True,
) -> Path:
    """Write a run folder by hand: a record, then a log with a reset and one end entry."""
    run = new_id()
    folder, _ = start_run(
        runs_dir,
        run=run,
        game=game,
        pack=Distribution("bulwark-fake", "1.0"),
        core=Distribution("bulwark-core", "0.1.0"),
        map=map,
        seed=1,
        settings={},
        capabilities=CAPABILITIES,
        commit=COMMIT,
        diff=b"",
    )
    if version_1:
        (folder / "events.jsonl").write_bytes(
            b'{"format":"bulwark-events/1","run":"' + run.encode() + b'"}\n'
            b'{"seq":0,"step":0,"t":0.0,"kind":"end","reason":"done","message":null}\n'
        )
        return folder
    log = EventLogWriter(folder)
    log.reset()
    if end:
        scores = [Score(s.name, s.direction, v) for s, v in zip(specs, values, strict=True)]
        if reason == "error":
            log.end("error", "boom")
        elif reason == "stopped":
            log.end("stopped", scores=scores)
        else:
            log.end("done", scores=scores, outcome=outcome)
    log.close()
    return folder


# ---- the scorer ----


class Fixed:
    """A fake scorer that lists `specs` and gives `values` for any observation."""

    def __init__(self, specs: Any = SPECS, values: Any = (1, 10)) -> None:
        self.specs = specs
        self.values = values

    def scores(self) -> Sequence[ScoreSpec]:
        return self.specs  # type: ignore[no-any-return]

    def score(self, observation: bytes) -> Sequence[int | float]:
        return self.values  # type: ignore[no-any-return]


def test_a_class_with_scores_and_score_fits_the_scorer_interface() -> None:
    scorer: Scorer = Fixed()  # mypy checks the fit
    assert check_specs(scorer.scores()) == SPECS


def test_check_specs_returns_a_tuple_in_the_scorers_order() -> None:
    assert check_specs(list(SPECS)) == SPECS


@pytest.mark.parametrize(
    ("specs", "message"),
    [
        ("kills", "lists its scores"),
        (None, "lists its scores"),
        ([], "at least one score"),
        ([("kills", HIGHER)], "each score must be a ScoreSpec"),
        ([ScoreSpec("", HIGHER)], "non-empty string"),
        ([ScoreSpec("a", HIGHER), ScoreSpec("a", LOWER)], "two scores are named 'a'"),
        ([ScoreSpec("a", "higher")], "direction must be a Direction"),  # type: ignore[arg-type]
    ],
)
def test_check_specs_refuses_a_list_the_log_cannot_hold(specs: Any, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        check_specs(specs)


def test_score_observation_pairs_each_value_with_its_spec() -> None:
    assert score_observation(SPECS, Fixed(values=[3, 2.5]), b"x") == (
        Score("kills", HIGHER, 3),
        Score("time", LOWER, 2.5),
    )


@pytest.mark.parametrize(
    ("values", "error", "message"),
    [
        ([1], ValueError, "gave 1 values for 2 scores"),
        ([1, 2, 3], ValueError, "gave 3 values for 2 scores"),
        (b"ab", ValueError, "returns a list of numbers"),
        (7, ValueError, "returns a list of numbers"),
        ([1, float("nan")], EventLogError, "score 'time': the value must be finite"),
        ([True, 1], EventLogError, "score 'kills': the value must be a number"),
    ],
)
def test_score_observation_refuses_values_that_do_not_fit(
    values: Any, error: type[Exception], message: str
) -> None:
    with pytest.raises(error, match=message):
        score_observation(SPECS, Fixed(values=values), b"x")


# ---- reading one run's scores ----


def test_read_scores_returns_the_runs_result(tmp_path: Path) -> None:
    folder = make_run(tmp_path, outcome=Outcome.WIN, values=(4, 2.5))
    assert read_scores(folder) == RunScores(
        run=folder.name,
        game="fake",
        map="map-a",
        reason="done",
        outcome=Outcome.WIN,
        scores=(Score("kills", HIGHER, 4), Score("time", LOWER, 2.5)),
    )


def test_read_scores_of_a_stopped_run_has_no_outcome(tmp_path: Path) -> None:
    result = read_scores(make_run(tmp_path, reason="stopped"))
    assert (result.reason, result.outcome) == ("stopped", None)


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"end": False}, "has no scores: its log has no end entry"),
        ({"reason": "error"}, "has no scores: it ended with an error"),
        ({"version_1": True}, "has no scores: its log is version 1, which holds none"),
    ],
)
def test_a_run_whose_log_has_no_scores_is_refused(
    tmp_path: Path, kwargs: dict[str, Any], message: str
) -> None:
    folder = make_run(tmp_path, **kwargs)
    with pytest.raises(ComparisonError, match=rf"run {folder.name} {message}"):
        read_scores(folder)
    other = make_run(tmp_path)
    for a, b in ((folder, other), (other, folder)):
        with pytest.raises(ComparisonError, match=rf"run {folder.name} {message}"):
            compare_runs(a, b)


# ---- comparing two runs ----


def test_the_outcomes_rank_win_then_none_then_loss() -> None:
    assert OUTCOME_RANK[Outcome.WIN] > OUTCOME_RANK[None] > OUTCOME_RANK[Outcome.LOSS]


@pytest.mark.parametrize(
    ("first", "second", "better"),
    [
        (Outcome.WIN, None, "a"),
        (None, Outcome.WIN, "b"),
        (None, Outcome.LOSS, "a"),
        (Outcome.LOSS, None, "b"),
        (Outcome.WIN, Outcome.LOSS, "a"),
        (Outcome.LOSS, Outcome.WIN, "b"),
    ],
)
def test_the_outcome_decides_first_whatever_the_scores(
    tmp_path: Path, first: Outcome | None, second: Outcome | None, better: str
) -> None:
    # The worse outcome has the better scores, so only the outcome can decide.
    a_values, b_values = ((0, 99), (9, 1)) if better == "a" else ((9, 1), (0, 99))
    a = make_run(tmp_path, outcome=first, values=a_values)
    b = make_run(tmp_path, outcome=second, values=b_values)
    result = compare_runs(a, b)
    assert (result.better, result.decided_by, result.score) == (better, "outcome", None)


def test_a_stopped_run_ranks_as_no_outcome(tmp_path: Path) -> None:
    stopped = make_run(tmp_path, reason="stopped", values=(9, 1))
    won = make_run(tmp_path, outcome=Outcome.WIN, values=(0, 99))
    lost = make_run(tmp_path, outcome=Outcome.LOSS, values=(9, 1))
    assert compare_runs(stopped, won).better == "b"
    assert compare_runs(stopped, lost).better == "a"
    no_outcome = make_run(tmp_path, values=(9, 1))
    assert compare_runs(stopped, no_outcome).decided_by == "tie"


@pytest.mark.parametrize(
    ("a_values", "b_values", "better", "score"),
    [
        ((5, 10), (4, 10), "a", "kills"),  # higher is better
        ((4, 10), (5, 10), "b", "kills"),
        ((5, 9), (5, 10), "a", "time"),  # lower is better
        ((5, 10), (5, 9), "b", "time"),
        ((5, 99), (4, 1), "a", "kills"),  # the first score that differs decides
        ((4, 1), (5, 99), "b", "kills"),
        ((5, 9.5), (5, 9.25), "b", "time"),
        ((-1, 0), (-2, 0), "a", "kills"),
    ],
)
def test_the_first_score_that_differs_decides_by_its_direction(
    tmp_path: Path, a_values: tuple[int, int], b_values: tuple[int, int], better: str, score: str
) -> None:
    a = make_run(tmp_path, outcome=Outcome.WIN, values=a_values)
    b = make_run(tmp_path, outcome=Outcome.WIN, values=b_values)
    result = compare_runs(a, b)
    assert (result.better, result.decided_by, result.score) == (better, "score", score)


def test_equal_outcomes_and_scores_tie(tmp_path: Path) -> None:
    a = make_run(tmp_path, outcome=Outcome.LOSS, values=(3, 2.0))
    b = make_run(tmp_path, outcome=Outcome.LOSS, values=(3, 2))
    result = compare_runs(a, b)
    assert result == Comparison(read_scores(a), read_scores(b), None, "tie", None)


def test_a_run_compared_with_itself_ties(tmp_path: Path) -> None:
    a = make_run(tmp_path)
    assert compare_runs(a, a).decided_by == "tie"


def test_a_comparison_holds_both_results(tmp_path: Path) -> None:
    a = make_run(tmp_path, values=(1, 1))
    b = make_run(tmp_path, values=(2, 1))
    result = compare_runs(a, b)
    assert (result.a.run, result.b.run) == (a.name, b.name)


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"game": "other"}, "different game: 'fake' and 'other'"),
        ({"map": "map-b"}, "different map: 'map-a' and 'map-b'"),
        (
            {"specs": (ScoreSpec("kills", HIGHER), ScoreSpec("time", HIGHER))},
            r"different list of scores: kills \(higher\), time \(lower\) and kills \(higher\), "
            r"time \(higher\)",
        ),
        (
            {"specs": (ScoreSpec("time", LOWER), ScoreSpec("kills", HIGHER))},
            "different list of scores",
        ),
        ({"specs": (ScoreSpec("kills", HIGHER),), "values": (1,)}, "different list of scores"),
        (
            {"specs": (ScoreSpec("kills", HIGHER), ScoreSpec("speed", LOWER))},
            "different list of scores",
        ),
    ],
)
def test_runs_that_cannot_be_compared_are_refused(
    tmp_path: Path, kwargs: dict[str, Any], message: str
) -> None:
    a = make_run(tmp_path)
    b = make_run(tmp_path, **kwargs)
    with pytest.raises(ComparisonError, match=message):
        compare_runs(a, b)


def test_runs_with_different_seeds_and_settings_still_compare(tmp_path: Path) -> None:
    a = make_run(tmp_path)
    run = new_id()
    folder, _ = start_run(
        tmp_path,
        run=run,
        game="fake",
        pack=Distribution("bulwark-fake", "2.0"),
        core=Distribution("bulwark-core", "0.1.0"),
        map="map-a",
        seed=99,
        settings={"speed": 3},
        capabilities=CAPABILITIES,
        commit=COMMIT,
        diff=b"",
    )
    with EventLogWriter(folder) as log:
        log.end("done", scores=[Score("kills", HIGHER, 2), Score("time", LOWER, 10)])
    assert compare_runs(a, folder).better == "b"


# ---- two runs the loop records ----


class Race:
    """A fake game: each step moves a counter by `speed`, and the episode ends at 30."""

    def __init__(self, speed: int) -> None:
        self.speed = speed
        self.at = 0

    def capabilities(self) -> Capabilities:
        return Capabilities(can_pause=True, fixed_step=True, seeded=Seeded.YES)

    def reset(self, map: str, seed: int, settings: Mapping[str, Any]) -> ResetResult:
        self.at = 0
        return ResetResult(settings={}, observation=b"0")

    def observe(self) -> bytes:
        return str(self.at).encode()

    def act(self, actions: Sequence[bytes]) -> list[ActionResult]:
        return [ActionResult("accepted") for _ in actions]

    def step(self, count: int) -> StepResult:
        self.at += self.speed * count
        if self.at >= 30:
            return StepResult(ended=True, observation=str(self.at).encode(), outcome=Outcome.WIN)
        return StepResult(ended=False)


class Distance:
    """A fake scorer: how far the counter got, higher is better."""

    def scores(self) -> Sequence[ScoreSpec]:
        return [ScoreSpec("distance", HIGHER)]

    def score(self, observation: bytes) -> Sequence[int | float]:
        return [int(observation)]


class Idle:
    def decide(self, observation: bytes) -> Sequence[bytes]:
        return []


def record_race(runs_dir: Path, speed: int, max_steps: int) -> Path:
    episode = run_episode(
        Race(speed),
        Idle(),
        scorer=Distance(),
        map="track",
        seed=speed,
        settings={},
        loop=LoopSettings(steps_per_decision=5, max_steps=max_steps),
        record=Recording(
            runs_dir=runs_dir,
            found=FoundAdapter("race", Distribution("bulwark-race", "1.0"), Race),
            core=Distribution("bulwark-core", "0.1.0"),
            commit=COMMIT,
            diff=b"",
        ),
    )
    assert episode.folder is not None
    return episode.folder


def test_two_recorded_runs_compare_on_their_logged_scores(tmp_path: Path) -> None:
    fast = record_race(tmp_path, speed=2, max_steps=100)  # reaches 30: a win
    slow = record_race(tmp_path, speed=1, max_steps=10)  # stopped at 10
    result = compare_runs(slow, fast)
    assert (result.better, result.decided_by) == ("b", "outcome")
    assert result.b.scores == (Score("distance", HIGHER, 30),)
    assert result.a.scores == (Score("distance", HIGHER, 10),)
    assert (result.a.reason, result.b.reason) == ("stopped", "done")
    slower = record_race(tmp_path, speed=1, max_steps=5)
    result = compare_runs(slow, slower)
    assert (result.better, result.decided_by, result.score) == ("a", "score", "distance")
