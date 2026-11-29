"""Scores, and how two runs compare on them (decision 0007).

A pack scores a run with a `Scorer`. It names each score and says whether a higher or a lower
value is better, and it turns one observation into one number per score. The core never reads
inside the observation: only the pack's scorer does. The run loop scores the last observation it
logged, and the event log's `end` entry holds the scores and the outcome.

`compare_runs` reads two run folders and ranks them:

1. On the outcome: a win, then no outcome, then a loss. A run the loop stopped has no outcome.
2. Then on each score, in the order the pack lists them. The first score whose values differ
   decides, by its direction. Values are compared exactly.
3. If nothing differs, the runs tie.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

from bulwark_core.events import (
    Direction,
    Outcome,
    Score,
    check_score_value,
    check_scores,
    read_events,
)
from bulwark_core.runs import read_run

__all__ = [
    "Comparison",
    "ComparisonError",
    "Direction",
    "RunScores",
    "Score",
    "ScoreSpec",
    "Scorer",
    "check_specs",
    "compare_runs",
    "read_scores",
    "score_observation",
]

OUTCOME_RANK: dict[Outcome | None, int] = {Outcome.WIN: 2, None: 1, Outcome.LOSS: 0}
"""How the outcomes rank: a win above no outcome, and no outcome above a loss."""


@dataclass(frozen=True)
class ScoreSpec:
    """One score a pack declares: its name, and whether a higher or a lower value is better."""

    name: str
    direction: Direction


class Scorer(Protocol):
    """How a pack turns its observation into scores. The run loop calls both methods."""

    def scores(self) -> Sequence[ScoreSpec]:
        """List the scores, in the order a comparison reads them. It must always give the same."""
        ...

    def score(self, observation: bytes) -> Sequence[int | float]:
        """Return one number per score, in the order `scores` lists them, for this observation."""
        ...


class ComparisonError(ValueError):
    """Two runs cannot be compared, or a run has no scores to compare."""


def check_specs(specs: object) -> tuple[ScoreSpec, ...]:
    """Return a scorer's list as a tuple, or raise ValueError if the event log could not hold it.

    There must be at least one score, each a ScoreSpec with a non-empty name no other has, and a
    Direction.
    """
    if isinstance(specs, str | bytes) or not isinstance(specs, Sequence):
        raise ValueError(f"a scorer lists its scores, got {type(specs).__name__}")
    checked = tuple(specs)
    for spec in checked:
        if not isinstance(spec, ScoreSpec):
            raise ValueError(f"each score must be a ScoreSpec, got {type(spec).__name__}")
    # A placeholder value checks the names and directions with the log's own rules.
    check_scores([Score(spec.name, spec.direction, 0) for spec in checked])
    return checked


def score_observation(
    specs: Sequence[ScoreSpec], scorer: Scorer, observation: bytes
) -> tuple[Score, ...]:
    """Score one observation with the scorer, and pair each value with its score's spec.

    Raises ValueError if the scorer gives the wrong number of values, or one the log cannot hold.
    """
    raw = scorer.score(observation)
    if isinstance(raw, str | bytes) or not isinstance(raw, Sequence):
        raise ValueError(f"a scorer returns a list of numbers, got {type(raw).__name__}")
    values = list(raw)
    if len(values) != len(specs):
        raise ValueError(f"the scorer gave {len(values)} values for {len(specs)} scores")
    for spec, value in zip(specs, values, strict=True):
        check_score_value(value, spec.name)
    return tuple(
        Score(spec.name, spec.direction, value) for spec, value in zip(specs, values, strict=True)
    )


@dataclass(frozen=True)
class RunScores:
    """A finished run's result, as its folder holds it.

    `reason` is the end entry's reason, `done` or `stopped`. `outcome` is None when the game
    decided none, or the loop stopped the run.
    """

    run: str
    game: str
    map: str
    reason: str
    outcome: Outcome | None
    scores: tuple[Score, ...]


@dataclass(frozen=True)
class Comparison:
    """How two runs compare.

    `better` is "a" or "b", the better run, or None when they tie. `decided_by` says what
    decided it: "outcome", "score", or "tie" when nothing differed. `score` names the deciding
    score when `decided_by` is "score", and is None otherwise.
    """

    a: RunScores
    b: RunScores
    better: Literal["a", "b"] | None
    decided_by: Literal["outcome", "score", "tie"]
    score: str | None = None


def read_scores(folder: Path) -> RunScores:
    """Read a run folder's record and event log, and return its result.

    Raises ComparisonError if the log has no scores: it has no end, it ended in an error, or it
    is a version 1 log, which holds none. A record or log that does not read raises its own error.
    """
    record = read_run(folder)
    log = read_events(folder)
    if not log.complete:
        raise ComparisonError(f"run {folder.name} has no scores: its log has no end entry")
    end = log.entries[-1]
    if log.version == 1:
        raise ComparisonError(
            f"run {folder.name} has no scores: its log is version 1, which holds none"
        )
    if end.scores is None:
        raise ComparisonError(f"run {folder.name} has no scores: it ended with an {end.reason}")
    return RunScores(
        run=record.run,
        game=record.game,
        map=record.map,
        reason=str(end.reason),
        outcome=end.outcome,
        scores=end.scores,
    )


def compare_runs(a: Path, b: Path) -> Comparison:
    """Read two run folders and rank them, as the module doc sets out.

    Raises ComparisonError if the runs have a different game, a different map, or a different
    list of scores (names, directions and order), or if either has no scores.
    """
    first = read_scores(a)
    second = read_scores(b)
    for label, left, right in (
        ("game", first.game, second.game),
        ("map", first.map, second.map),
    ):
        if left != right:
            raise ComparisonError(f"the runs have a different {label}: {left!r} and {right!r}")
    if _specs(first) != _specs(second):
        raise ComparisonError(
            f"the runs have a different list of scores: {_describe(first)} and {_describe(second)}"
        )
    rank_a, rank_b = OUTCOME_RANK[first.outcome], OUTCOME_RANK[second.outcome]
    if rank_a != rank_b:
        return Comparison(first, second, "a" if rank_a > rank_b else "b", "outcome")
    for mine, theirs in zip(first.scores, second.scores, strict=True):
        if mine.value != theirs.value:
            a_higher = mine.value > theirs.value
            a_better = a_higher if mine.direction is Direction.HIGHER else not a_higher
            return Comparison(first, second, "a" if a_better else "b", "score", mine.name)
    return Comparison(first, second, None, "tie")


def _specs(result: RunScores) -> tuple[ScoreSpec, ...]:
    return tuple(ScoreSpec(score.name, score.direction) for score in result.scores)


def _describe(result: RunScores) -> str:
    return ", ".join(f"{score.name} ({score.direction.value})" for score in result.scores)
