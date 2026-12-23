"""The agent interface and the core run loop.

The loop runs one episode of a game through its adapter, as the architecture doc's "The run
loop" sets out. Each decision is one pass of:

    actions = agent.decide(observation)
    results = adapter.act(actions)
    result = adapter.step(steps_per_decision)
    observation = result.observation if result.ended else adapter.observe()

The loop runs a game that can pause only. It stops when the episode ends, or when it has asked
for `max_steps` steps. It then scores the last observation it logged with the pack's scorer, as
decision 0007 sets. Given a `Recording`, it writes the run folder as decision 0004 sets: the run
record once `reset` returns, then one event log entry per call, and the scores and the outcome in
the `end` entry.
"""

import contextlib
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Any, Protocol

from bulwark_core.adapter import Adapter, EpisodeEndedError, Outcome
from bulwark_core.events import ActionResult, EventLogWriter, Score
from bulwark_core.lookup import FoundAdapter
from bulwark_core.runs import Distribution, installed_core, new_run_id, start_run
from bulwark_core.scoring import Scorer, ScoreSpec, check_specs, score_observation

__all__ = [
    "Agent",
    "CannotPauseError",
    "Episode",
    "LoopSettings",
    "Recording",
    "run_episode",
]


class Agent(Protocol):
    """A policy: it reads an observation and returns the actions to send.

    The observation and each action are bytes in the pack's schema. An agent written for one
    pack decodes and encodes them with that pack's own code, so the core never reads them.
    """

    def decide(self, observation: bytes) -> Sequence[bytes]:
        """Return the actions to send for this observation, in order. An empty list sends none."""
        ...


class CannotPauseError(Exception):
    """The game cannot pause, and the loop runs only a game that waits between calls."""


def _check_count(value: object, label: str) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{label} must be a whole number of 1 or more, got {value!r}")


@dataclass(frozen=True)
class LoopSettings:
    """How the loop runs an episode. The run record holds these under `settings.loop`.

    `steps_per_decision`: the steps one `step` call asks for, between two decisions.
    `max_steps`: the loop stops the run once it has asked for this many steps in all. None runs
    until the episode ends. The last step asks for only the steps left, so the total is exact.
    """

    steps_per_decision: int
    max_steps: int | None = None

    def __post_init__(self) -> None:
        _check_count(self.steps_per_decision, "steps_per_decision")
        if self.max_steps is not None:
            _check_count(self.max_steps, "max_steps")

    def as_settings(self) -> dict[str, Any]:
        """Return the settings as the run record holds them."""
        return {"steps_per_decision": self.steps_per_decision, "max_steps": self.max_steps}


@dataclass(frozen=True)
class Recording:
    """Where and how to record a run. Each value goes into the run record as decision 0004 sets.

    `found` is what `bulwark_core.lookup.find_adapter` returned for the run's game. The record
    takes its `game` and `pack` from it, never from the caller, and the loop refuses an adapter
    whose type is not exactly the class it found, a subclass included, so the record names the
    code that ran. `run` is the run id, a new one when None. `agent` is the agent's
    configuration, which the record holds under `settings.agent`. `clock` times the event log's
    entries. `core` is the core the record names. It defaults to the installed `bulwark-core`,
    read when the `Recording` is made. A test can pass another to set the version a record holds.
    """

    runs_dir: Path
    found: FoundAdapter
    commit: str
    diff: bytes
    core: Distribution = field(default_factory=installed_core)
    agent: Mapping[str, Any] = field(default_factory=dict)
    run: str | None = None
    clock: Callable[[], float] = time.monotonic


@dataclass(frozen=True)
class Episode:
    """What the loop returns once it stops.

    `ended` is True when the episode ended, and False when the loop stopped it at `max_steps`.
    `outcome` and `final_observation` are what the ending step reported, or None when it gave
    none or the loop stopped the run. `steps` counts the steps the loop asked for. A step that
    ended the episode may have run fewer, so on such a run this can count more than ran.
    `settings` are the adapter's resolved settings. `scores` are the scores of the last observation
    the loop logged: the final one when the ending step gave one. `folder` is the run folder when
    recorded.
    """

    ended: bool
    outcome: Outcome | None
    final_observation: bytes | None
    steps: int
    decisions: int
    settings: Mapping[str, Any]
    scores: tuple[Score, ...]
    folder: Path | None = None


class _Scoring:
    """The pack's scorer, its checked list of scores, and the last observation the loop logged."""

    def __init__(self, scorer: Scorer, specs: tuple[ScoreSpec, ...], first: bytes) -> None:
        self.scorer = scorer
        self.specs = specs
        self.last = first

    def scores(self) -> tuple[Score, ...]:
        return score_observation(self.specs, self.scorer, self.last)


class _NoLog:
    """Stands in for the event log when the run is not recorded."""

    def reset(self) -> None:
        pass

    def observation(self, data: bytes) -> None:
        pass

    def actions(self, data: list[bytes]) -> None:
        pass

    def results(self, results: list[ActionResult]) -> None:
        pass

    def step(self, count: int) -> None:
        pass

    def end(
        self,
        reason: str,
        message: str | None = None,
        *,
        scores: Sequence[Score] | None = None,
        outcome: Outcome | None = None,
    ) -> None:
        pass

    def close(self) -> None:
        pass


def run_episode(
    adapter: Adapter,
    agent: Agent,
    *,
    scorer: Scorer,
    map: str,
    seed: int,
    settings: Mapping[str, Any],
    loop: LoopSettings,
    record: Recording | None = None,
) -> Episode:
    """Run one episode, from `reset` until it ends or reaches `loop.max_steps`, and return it.

    `scorer` is the pack's scorer. The loop checks its list of scores before `reset`, and scores
    the last observation it logged once the run ends or stops.

    Raises CannotPauseError, before `reset`, if the adapter reports that the game cannot pause,
    and ValueError, before `reset` too, if the scorer's list of scores is not one the log can
    hold, or if the run is recorded and the adapter's type is not exactly the class the lookup
    found. An error from the adapter, the agent or the scorer ends a recorded run with the reason
    `error`, and an interrupt ends it with `stopped`. The loop then raises the error again.
    """
    if record is not None and type(adapter) is not record.found.adapter_class:
        raise ValueError(
            f"the adapter is a {type(adapter).__name__}, not the "
            f"{record.found.adapter_class.__name__} found for the game {record.found.game!r}, so "
            "the run record would name the wrong code"
        )
    capabilities = adapter.capabilities()
    if not capabilities.can_pause:
        raise CannotPauseError(
            "the game cannot pause, so a step's count may not be the steps that ran; the loop "
            "runs only a game that waits between calls"
        )
    specs = check_specs(scorer.scores())
    first = adapter.reset(map, seed, settings)
    scoring = _Scoring(scorer, specs, first.observation)
    log: EventLogWriter | _NoLog = _NoLog()
    folder: Path | None = None
    if record is not None:
        folder, _ = start_run(
            record.runs_dir,
            run=record.run if record.run is not None else new_run_id(),
            game=record.found.game,
            pack=record.found.pack,
            core=record.core,
            map=map,
            seed=seed,
            settings={
                "adapter": dict(first.settings),
                "agent": dict(record.agent),
                "loop": loop.as_settings(),
            },
            capabilities=capabilities,
            commit=record.commit,
            diff=record.diff,
        )
        log = EventLogWriter(folder, clock=record.clock)
    try:
        episode = _play(adapter, agent, scoring, loop, log)
    except KeyboardInterrupt:
        _end_quietly(log, "stopped", "a person stopped the run", scoring)
        raise
    except BaseException as error:
        _end_quietly(log, "error", _describe(error), None)
        raise
    finally:
        log.close()
    return Episode(
        ended=episode.ended,
        outcome=episode.outcome,
        final_observation=episode.final_observation,
        steps=episode.steps,
        decisions=episode.decisions,
        settings=MappingProxyType(dict(first.settings)),
        scores=episode.scores,
        folder=folder,
    )


@dataclass(frozen=True)
class _Played:
    ended: bool
    outcome: Outcome | None
    final_observation: bytes | None
    steps: int
    decisions: int
    scores: tuple[Score, ...]


def _play(
    adapter: Adapter,
    agent: Agent,
    scoring: _Scoring,
    loop: LoopSettings,
    log: EventLogWriter | _NoLog,
) -> _Played:
    observation = scoring.last
    log.reset()
    log.observation(observation)
    steps = 0
    decisions = 0
    while True:
        if loop.max_steps is not None and steps >= loop.max_steps:
            scores = scoring.scores()
            log.end(
                "stopped", f"the run reached its limit of {loop.max_steps} steps", scores=scores
            )
            return _Played(False, None, None, steps, decisions, scores)
        actions = _actions(agent.decide(observation))
        decisions += 1
        count = loop.steps_per_decision
        if loop.max_steps is not None:
            count = min(count, loop.max_steps - steps)
        try:
            if actions:
                log.actions(actions)
                results = adapter.act(actions)
                if len(results) != len(actions):
                    raise ValueError(
                        f"the adapter gave {len(results)} results for {len(actions)} actions"
                    )
                log.results(results)
            result = adapter.step(count)
            log.step(count)
            steps += count
            if not result.ended:
                observation = adapter.observe()
                log.observation(observation)
                scoring.last = observation
                continue
        except EpisodeEndedError:
            scores = scoring.scores()
            log.end("done", "the episode ended between two calls", scores=scores, outcome=None)
            return _Played(True, None, None, steps, decisions, scores)
        if result.observation is not None:
            log.observation(result.observation)
            scoring.last = result.observation
        scores = scoring.scores()
        log.end("done", None, scores=scores, outcome=result.outcome)
        return _Played(True, result.outcome, result.observation, steps, decisions, scores)


def _actions(actions: Sequence[bytes]) -> list[bytes]:
    if isinstance(actions, bytes | str):
        raise TypeError(f"the agent must return a list of actions, got {type(actions).__name__}")
    checked = list(actions)
    for action in checked:
        if not isinstance(action, bytes):
            raise TypeError(f"each action must be bytes, got {type(action).__name__}")
    return checked


def _describe(error: BaseException) -> str:
    """Return the error's type and message as text the log can hold, whatever the message holds."""
    text = f"{type(error).__name__}: {error}"
    return text.encode("utf-8", "backslashreplace").decode("utf-8")


def _end_quietly(
    log: EventLogWriter | _NoLog, reason: str, message: str, scoring: _Scoring | None
) -> None:
    """End the log after a failure, if it still can be. The first error is the one that counts.

    A stopped end holds the scores of the last logged observation, so `scoring` is given for it,
    and None for an error end, which holds none. A log a failed write closed refuses the end, a
    log whose clock failed cannot time it, and a scorer that fails gives no scores. Each way the
    end is left out, the log reads as incomplete, and the loop raises the first error.
    """
    with contextlib.suppress(Exception):
        scores = scoring.scores() if scoring is not None else None
        log.end(reason, message, scores=scores)
