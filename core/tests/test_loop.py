"""Tests for the core run loop and the agent interface, on a fake adapter and a fake agent."""

import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest

from bulwark_core import loop
from bulwark_core.adapter import (
    ActionResult,
    Capabilities,
    EpisodeEndedError,
    Outcome,
    ResetResult,
    Seeded,
    StepResult,
)
from bulwark_core.events import Entry, EventLogWriter, Score, read_events
from bulwark_core.lookup import FoundAdapter
from bulwark_core.loop import (
    Agent,
    CannotPauseError,
    Episode,
    LoopSettings,
    Recording,
    run_episode,
)
from bulwark_core.runs import Distribution, read_run
from bulwark_core.scoring import Direction, Scorer, ScoreSpec

RUN = "20261129-120000-abc123"
COMMIT = "0123456789abcdef0123456789abcdef01234567"


class FakeGame:
    """A fake adapter: a counter that a step advances, and an episode that ends at a set step.

    `ends_at` is the step the game ends in, with `outcome` and a final observation. `gone_at`
    makes `observe` and `act` raise EpisodeEndedError once that many steps have run, as when
    another map loads between two calls. `fail` names a method that raises RuntimeError.
    """

    def __init__(
        self,
        ends_at: int | None = None,
        *,
        outcome: Outcome | None = Outcome.WIN,
        final: bool = True,
        can_pause: bool = True,
        fixed_step: bool = True,
        seeded: Seeded = Seeded.YES,
    ) -> None:
        self.ends_at = ends_at
        self.outcome = outcome
        self.final = final
        self.can_pause = can_pause
        self.fixed_step = fixed_step
        self.seeded = seeded
        self.steps = 0
        self.gone_at: int | None = None
        self.fail: str | None = None
        self.calls: list[tuple[str, Any]] = []
        self.short_results = False

    def _check(self, method: str) -> None:
        # A loop that never stops would fill memory with calls, so the fake stops it first.
        assert len(self.calls) < 1000, "the loop did not stop"
        if self.fail == method:
            raise RuntimeError(f"{method} broke")

    def capabilities(self) -> Capabilities:
        self.calls.append(("capabilities", None))
        return Capabilities(
            can_pause=self.can_pause, fixed_step=self.fixed_step, seeded=self.seeded
        )

    def reset(self, map: str, seed: int, settings: Mapping[str, Any]) -> ResetResult:
        self.calls.append(("reset", (map, seed, dict(settings))))
        self._check("reset")
        self.steps = 0
        return ResetResult(settings={"level": 1, **settings}, observation=b"at 0")

    def observe(self) -> bytes:
        self.calls.append(("observe", None))
        self._check("observe")
        if self.gone_at is not None and self.steps >= self.gone_at:
            raise EpisodeEndedError("another map loaded")
        return f"at {self.steps}".encode()

    def act(self, actions: Sequence[bytes]) -> list[ActionResult]:
        self.calls.append(("act", list(actions)))
        self._check("act")
        if self.gone_at is not None and self.steps >= self.gone_at:
            raise EpisodeEndedError("another map loaded")
        results = [
            ActionResult("accepted") if a != b"bad" else ActionResult("refused", "no")
            for a in actions
        ]
        return results[:-1] if self.short_results else results

    def step(self, count: int) -> StepResult:
        self.calls.append(("step", count))
        self._check("step")
        self.steps += count
        if self.ends_at is not None and self.steps >= self.ends_at:
            self.steps = self.ends_at
            final = f"final {self.steps}".encode() if self.final else None
            return StepResult(ended=True, observation=final, outcome=self.outcome)
        return StepResult(ended=False)

    def methods(self) -> list[str]:
        return [name for name, _ in self.calls]


class Scripted:
    """A fake agent: it records what it saw and sends one action named for the observation."""

    def __init__(self, actions: Sequence[bytes] | None = None) -> None:
        self.seen: list[bytes] = []
        self.actions = actions

    def decide(self, observation: bytes) -> Sequence[bytes]:
        self.seen.append(observation)
        if self.actions is not None:
            return self.actions
        return [b"act " + observation]


class Counter:
    """A fake scorer: the step number at the end of an observation, and the observation's length.

    The step number is better higher, and the length better lower. `fail` makes `score` raise.
    """

    def __init__(self) -> None:
        self.seen: list[bytes] = []
        self.fail = False

    def scores(self) -> Sequence[ScoreSpec]:
        return [ScoreSpec("step", Direction.HIGHER), ScoreSpec("length", Direction.LOWER)]

    def score(self, observation: bytes) -> Sequence[int | float]:
        self.seen.append(observation)
        if self.fail:
            raise RuntimeError("score broke")
        return [int(observation.split()[-1]), float(len(observation))]


def scored(observation: bytes) -> tuple[Score, ...]:
    """The scores Counter gives an observation."""
    return (
        Score("step", Direction.HIGHER, int(observation.split()[-1])),
        Score("length", Direction.LOWER, float(len(observation))),
    )


FOUND = FoundAdapter("fake", Distribution("bulwark-fake", "1.0"), FakeGame)
"""What a lookup of the fake game would find."""


def recording(tmp_path: Path, **extra: Any) -> Recording:
    values: dict[str, Any] = {"run": RUN, "clock": lambda: 0.0, **extra}
    return Recording(
        runs_dir=tmp_path / "runs",
        found=FOUND,
        core=Distribution("bulwark-core", "0.1.0"),
        commit=COMMIT,
        diff=b"",
        **values,
    )


def play(
    game: FakeGame,
    agent: Agent | None = None,
    settings: LoopSettings | None = None,
    record: Recording | None = None,
    scorer: Scorer | None = None,
) -> Episode:
    return run_episode(
        game,
        agent if agent is not None else Scripted(),
        scorer=scorer if scorer is not None else Counter(),
        map="map-a",
        seed=7,
        settings={"speed": 2},
        loop=settings if settings is not None else LoopSettings(steps_per_decision=10),
        record=record,
    )


def kinds(entries: Sequence[Entry]) -> list[str]:
    return [entry.kind for entry in entries]


# ---- the agent interface ----


def test_a_class_with_decide_fits_the_agent_interface() -> None:
    agent: Agent = Scripted()  # mypy checks the fit
    assert agent.decide(b"x") == [b"act x"]


# ---- loop settings ----


def test_loop_settings_hold_what_they_are_given() -> None:
    settings = LoopSettings(steps_per_decision=60, max_steps=600)
    assert settings.as_settings() == {"steps_per_decision": 60, "max_steps": 600}
    assert LoopSettings(steps_per_decision=1).as_settings() == {
        "steps_per_decision": 1,
        "max_steps": None,
    }


@pytest.mark.parametrize("value", [0, -1, True, 1.0, "10", None])
def test_loop_settings_refuse_steps_per_decision_below_one_or_not_whole(value: object) -> None:
    with pytest.raises(ValueError, match="steps_per_decision"):
        LoopSettings(steps_per_decision=value)  # type: ignore[arg-type]


@pytest.mark.parametrize("value", [0, -1, False, 2.5])
def test_loop_settings_refuse_max_steps_below_one_or_not_whole(value: object) -> None:
    with pytest.raises(ValueError, match="max_steps"):
        LoopSettings(steps_per_decision=1, max_steps=value)  # type: ignore[arg-type]


# ---- running an episode ----


def test_the_loop_runs_a_fake_adapter_until_the_episode_ends() -> None:
    game = FakeGame(ends_at=25)
    agent = Scripted()
    episode = play(game, agent)
    assert episode == Episode(
        ended=True,
        outcome=Outcome.WIN,
        final_observation=b"final 25",
        steps=30,
        decisions=3,
        settings={"level": 1, "speed": 2},
        scores=scored(b"final 25"),
    )
    assert agent.seen == [b"at 0", b"at 10", b"at 20"]
    assert game.calls == [
        ("capabilities", None),
        ("reset", ("map-a", 7, {"speed": 2})),
        ("act", [b"act at 0"]),
        ("step", 10),
        ("observe", None),
        ("act", [b"act at 10"]),
        ("step", 10),
        ("observe", None),
        ("act", [b"act at 20"]),
        ("step", 10),
    ]


def test_no_observe_follows_the_step_that_ended_the_episode() -> None:
    game = FakeGame(ends_at=10)
    play(game)
    assert game.methods()[-1] == "step"
    assert game.methods().count("observe") == 0


def test_the_loop_reports_a_loss_and_no_outcome_as_the_adapter_gives_them() -> None:
    assert play(FakeGame(ends_at=10, outcome=Outcome.LOSS)).outcome is Outcome.LOSS
    episode = play(FakeGame(ends_at=10, outcome=None, final=False))
    assert episode.ended
    assert episode.outcome is None
    assert episode.final_observation is None


def test_an_agent_with_no_actions_sends_no_act() -> None:
    game = FakeGame(ends_at=20)
    episode = play(game, Scripted(actions=[]))
    assert "act" not in game.methods()
    assert episode.decisions == 2


def test_the_loop_stops_at_max_steps_and_asks_only_for_the_steps_left() -> None:
    game = FakeGame()
    episode = play(game, settings=LoopSettings(steps_per_decision=10, max_steps=25))
    assert [arg for name, arg in game.calls if name == "step"] == [10, 10, 5]
    assert episode.ended is False
    assert episode.outcome is None
    assert episode.final_observation is None
    assert episode.steps == 25
    assert episode.decisions == 3


def test_max_steps_that_the_steps_fill_exactly_runs_no_extra_decision() -> None:
    game = FakeGame()
    episode = play(game, settings=LoopSettings(steps_per_decision=10, max_steps=20))
    assert [arg for name, arg in game.calls if name == "step"] == [10, 10]
    assert episode.decisions == 2


def test_an_episode_that_ends_on_the_last_allowed_step_counts_as_ended() -> None:
    game = FakeGame(ends_at=20)
    episode = play(game, settings=LoopSettings(steps_per_decision=10, max_steps=20))
    assert episode.ended
    assert episode.outcome is Outcome.WIN


def test_an_episode_that_ended_between_calls_on_observe_ends_the_loop() -> None:
    game = FakeGame()
    game.gone_at = 20
    episode = play(game)
    assert episode.ended
    assert episode.outcome is None
    assert episode.final_observation is None
    assert episode.steps == 20
    assert game.methods()[-1] == "observe"


def test_an_episode_that_ended_between_calls_on_act_ends_the_loop() -> None:
    game = FakeGame()
    game.gone_at = 0
    episode = play(game)
    assert episode.ended
    assert episode.steps == 0
    assert game.methods() == ["capabilities", "reset", "act"]


def test_the_loop_refuses_a_game_that_cannot_pause_before_reset() -> None:
    game = FakeGame(can_pause=False)
    with pytest.raises(CannotPauseError, match="cannot pause"):
        play(game)
    assert game.methods() == ["capabilities"]


def test_the_episode_keeps_a_read_only_copy_of_the_settings() -> None:
    episode = play(FakeGame(ends_at=10))
    with pytest.raises(TypeError):
        episode.settings["level"] = 2  # type: ignore[index]


@pytest.mark.parametrize(
    ("actions", "message"),
    [
        (b"raw", "list of actions"),
        ("text", "list of actions"),
        (["text"], "must be bytes"),
        ([b"ok", 3], "must be bytes"),
    ],
)
def test_the_loop_refuses_an_agent_that_returns_something_other_than_actions(
    actions: Any, message: str
) -> None:
    game = FakeGame(ends_at=10)
    with pytest.raises(TypeError, match=message):
        play(game, Scripted(actions=actions))
    assert "act" not in game.methods()


def test_the_loop_refuses_an_adapter_that_gives_the_wrong_number_of_results() -> None:
    game = FakeGame(ends_at=10)
    game.short_results = True
    with pytest.raises(ValueError, match="0 results for 1 actions"):
        play(game)


# ---- recording a run ----


def test_a_recorded_run_writes_the_record_and_a_log_that_replays(tmp_path: Path) -> None:
    game = FakeGame(ends_at=15)
    record = recording(tmp_path, agent={"policy": "scripted"})
    episode = play(game, Scripted(actions=[b"go", b"bad"]), record=record)
    folder = tmp_path / "runs" / RUN
    assert episode.folder == folder
    run = read_run(folder)
    assert (run.game, run.map, run.seed) == ("fake", "map-a", 7)
    assert run.pack == Distribution("bulwark-fake", "1.0")
    assert run.settings == {
        "adapter": {"level": 1, "speed": 2},
        "agent": {"policy": "scripted"},
        "loop": {"steps_per_decision": 10, "max_steps": None},
    }
    log = read_events(folder)
    assert log.complete
    assert kinds(log.entries) == [
        "reset",
        "observation",
        "actions",
        "results",
        "step",
        "observation",
        "actions",
        "results",
        "step",
        "observation",
        "end",
    ]
    entries = log.entries
    assert entries[1].data == b"at 0"
    assert entries[2].actions == (b"go", b"bad")
    assert entries[3].results == (ActionResult("accepted"), ActionResult("refused", "no"))
    assert entries[4].step == 10
    assert entries[5].data == b"at 10"
    assert entries[8].step == 20
    assert entries[9].data == b"final 15"
    assert (entries[10].reason, entries[10].message) == ("done", None)


def test_a_recorded_run_with_no_final_observation_logs_none(tmp_path: Path) -> None:
    play(FakeGame(ends_at=10, outcome=None, final=False), record=recording(tmp_path))
    log = read_events(tmp_path / "runs" / RUN)
    assert kinds(log.entries) == ["reset", "observation", "actions", "results", "step", "end"]


@pytest.mark.parametrize(
    ("fixed_step", "seeded"),
    [(True, Seeded.YES), (True, Seeded.NO), (False, Seeded.UNMEASURED)],
)
def test_a_recorded_run_writes_the_capabilities_the_adapter_reported_before_reset(
    tmp_path: Path, fixed_step: bool, seeded: Seeded
) -> None:
    game = FakeGame(ends_at=10, fixed_step=fixed_step, seeded=seeded)
    play(game, record=recording(tmp_path))
    written = json.loads((tmp_path / "runs" / RUN / "run.json").read_text(encoding="utf-8"))
    assert written["format"] == "bulwark-run/2"
    assert written["capabilities"] == {
        "can_pause": True,
        "fixed_step": fixed_step,
        "seeded": seeded.value,
    }
    assert read_run(tmp_path / "runs" / RUN).capabilities == Capabilities(
        can_pause=True, fixed_step=fixed_step, seeded=seeded
    )
    # The loop asks once, before reset.
    assert [name for name in game.methods() if name in ("capabilities", "reset")] == [
        "capabilities",
        "reset",
    ]


def test_a_recorded_run_stopped_at_max_steps_ends_stopped(tmp_path: Path) -> None:
    settings = LoopSettings(steps_per_decision=10, max_steps=10)
    play(FakeGame(), settings=settings, record=recording(tmp_path))
    log = read_events(tmp_path / "runs" / RUN)
    assert kinds(log.entries)[-2:] == ["observation", "end"]
    end = log.entries[-1]
    assert (end.reason, end.message) == ("stopped", "the run reached its limit of 10 steps")
    assert end.step == 10
    assert read_run(tmp_path / "runs" / RUN).settings["loop"] == {
        "steps_per_decision": 10,
        "max_steps": 10,
    }


def test_a_recorded_run_that_ended_between_calls_ends_done(tmp_path: Path) -> None:
    game = FakeGame()
    game.gone_at = 10
    play(game, record=recording(tmp_path))
    log = read_events(tmp_path / "runs" / RUN)
    assert kinds(log.entries) == ["reset", "observation", "actions", "results", "step", "end"]
    end = log.entries[-1]
    assert (end.reason, end.message) == ("done", "the episode ended between two calls")


def test_a_recorded_run_with_no_actions_logs_none(tmp_path: Path) -> None:
    play(FakeGame(ends_at=10), Scripted(actions=[]), record=recording(tmp_path))
    log = read_events(tmp_path / "runs" / RUN)
    assert kinds(log.entries) == ["reset", "observation", "step", "observation", "end"]


def test_a_recorded_run_times_its_entries_with_the_recordings_clock(tmp_path: Path) -> None:
    ticks = iter(range(100))
    play(FakeGame(ends_at=10), record=recording(tmp_path, clock=lambda: float(next(ticks))))
    times = [entry.t for entry in read_events(tmp_path / "runs" / RUN).entries]
    assert times == [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0]


@pytest.mark.parametrize("method", ["act", "step", "observe"])
def test_an_adapter_error_ends_a_recorded_run_with_error_and_raises(
    tmp_path: Path, method: str
) -> None:
    game = FakeGame()
    game.fail = method
    with pytest.raises(RuntimeError, match=f"{method} broke"):
        play(game, record=recording(tmp_path))
    log = read_events(tmp_path / "runs" / RUN)
    assert log.complete
    end = log.entries[-1]
    assert (end.reason, end.message) == ("error", f"RuntimeError: {method} broke")


def test_an_agent_error_ends_a_recorded_run_with_error_and_raises(tmp_path: Path) -> None:
    class Broken:
        def decide(self, observation: bytes) -> Sequence[bytes]:
            raise ZeroDivisionError("no plan")

    with pytest.raises(ZeroDivisionError):
        play(FakeGame(), Broken(), record=recording(tmp_path))
    end = read_events(tmp_path / "runs" / RUN).entries[-1]
    assert (end.reason, end.message) == ("error", "ZeroDivisionError: no plan")


def test_an_error_message_the_log_cannot_hold_is_escaped(tmp_path: Path) -> None:
    class Odd:
        def decide(self, observation: bytes) -> Sequence[bytes]:
            raise ValueError("bad " + chr(0xD800))

    with pytest.raises(ValueError, match="bad"):
        play(FakeGame(), Odd(), record=recording(tmp_path))
    end = read_events(tmp_path / "runs" / RUN).entries[-1]
    assert (end.reason, end.message) == ("error", "ValueError: bad \\ud800")


def test_a_log_that_cannot_end_still_closes_and_the_first_error_is_raised(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    closed: list[bool] = []

    class Watched(EventLogWriter):
        def close(self) -> None:
            closed.append(True)
            super().close()

    monkeypatch.setattr(loop, "EventLogWriter", Watched)
    calls = iter(range(100))

    def clock() -> float:
        # The writer reads the clock once to start, then once per entry. The 4th entry fails.
        number = next(calls)
        if number >= 4:
            raise RuntimeError(f"clock broke {number}")
        return 0.0

    with pytest.raises(RuntimeError, match=r"^clock broke 4$"):
        play(FakeGame(), record=recording(tmp_path, clock=clock))
    log = read_events(tmp_path / "runs" / RUN)
    assert not log.complete
    assert kinds(log.entries) == ["reset", "observation", "actions"]
    assert closed


def test_an_interrupt_ends_a_recorded_run_stopped_and_raises(tmp_path: Path) -> None:
    class Interrupted:
        def decide(self, observation: bytes) -> Sequence[bytes]:
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        play(FakeGame(), Interrupted(), record=recording(tmp_path))
    end = read_events(tmp_path / "runs" / RUN).entries[-1]
    assert (end.reason, end.message) == ("stopped", "a person stopped the run")


def test_a_failed_reset_records_nothing(tmp_path: Path) -> None:
    game = FakeGame()
    game.fail = "reset"
    with pytest.raises(RuntimeError):
        play(game, record=recording(tmp_path))
    assert not (tmp_path / "runs").exists()


def test_a_recorded_run_gets_a_new_run_id_when_none_is_given(tmp_path: Path) -> None:
    record = Recording(
        runs_dir=tmp_path / "runs",
        found=FOUND,
        core=Distribution("bulwark-core", "0.1.0"),
        commit=COMMIT,
        diff=b"a change\n",
    )
    episode = play(FakeGame(ends_at=10), record=record)
    assert episode.folder is not None
    run = read_run(episode.folder)
    assert run.run == episode.folder.name
    assert run.settings["agent"] == {}
    assert run.code.diff is not None
    assert read_events(episode.folder).complete


def test_a_run_that_is_not_recorded_has_no_folder() -> None:
    assert play(FakeGame(ends_at=10)).folder is None


# ---- scoring a run ----


def test_the_loop_scores_the_final_observation_once(tmp_path: Path) -> None:
    scorer = Counter()
    episode = play(FakeGame(ends_at=15), record=recording(tmp_path), scorer=scorer)
    assert scorer.seen == [b"final 15"]
    assert episode.scores == scored(b"final 15")
    end = read_events(tmp_path / "runs" / RUN).entries[-1]
    assert (end.reason, end.scores, end.outcome) == ("done", scored(b"final 15"), Outcome.WIN)


@pytest.mark.parametrize("outcome", [Outcome.LOSS, None])
def test_a_done_end_logs_the_outcome_the_step_gave(tmp_path: Path, outcome: Outcome | None) -> None:
    play(FakeGame(ends_at=10, outcome=outcome), record=recording(tmp_path))
    assert read_events(tmp_path / "runs" / RUN).entries[-1].outcome is outcome


def test_with_no_final_observation_the_loop_scores_the_last_one_it_logged(tmp_path: Path) -> None:
    scorer = Counter()
    game = FakeGame(ends_at=25, outcome=Outcome.LOSS, final=False)
    episode = play(game, record=recording(tmp_path), scorer=scorer)
    assert scorer.seen == [b"at 20"]
    end = read_events(tmp_path / "runs" / RUN).entries[-1]
    assert (end.scores, end.outcome) == (scored(b"at 20"), Outcome.LOSS)
    assert episode.scores == scored(b"at 20")


def test_an_episode_that_ended_between_calls_scores_the_last_observation(tmp_path: Path) -> None:
    game = FakeGame()
    game.gone_at = 20
    episode = play(game, record=recording(tmp_path))
    end = read_events(tmp_path / "runs" / RUN).entries[-1]
    assert (end.reason, end.scores, end.outcome) == ("done", scored(b"at 10"), None)
    assert episode.scores == scored(b"at 10")


def test_a_run_stopped_at_max_steps_logs_its_scores_and_no_outcome(tmp_path: Path) -> None:
    settings = LoopSettings(steps_per_decision=10, max_steps=20)
    episode = play(FakeGame(), settings=settings, record=recording(tmp_path))
    end = read_events(tmp_path / "runs" / RUN).entries[-1]
    assert (end.reason, end.scores, end.outcome) == ("stopped", scored(b"at 20"), None)
    assert episode.scores == scored(b"at 20")


def test_an_interrupt_logs_the_scores_of_the_last_observation(tmp_path: Path) -> None:
    class Later:
        def __init__(self) -> None:
            self.calls = 0

        def decide(self, observation: bytes) -> Sequence[bytes]:
            self.calls += 1
            if self.calls == 3:
                raise KeyboardInterrupt
            return []

    with pytest.raises(KeyboardInterrupt):
        play(FakeGame(), Later(), record=recording(tmp_path))
    end = read_events(tmp_path / "runs" / RUN).entries[-1]
    assert (end.reason, end.scores, end.outcome) == ("stopped", scored(b"at 20"), None)


def test_an_interrupt_whose_scorer_fails_leaves_the_log_incomplete(tmp_path: Path) -> None:
    class Interrupted:
        def decide(self, observation: bytes) -> Sequence[bytes]:
            raise KeyboardInterrupt

    scorer = Counter()
    scorer.fail = True
    with pytest.raises(KeyboardInterrupt):
        play(FakeGame(), Interrupted(), record=recording(tmp_path), scorer=scorer)
    log = read_events(tmp_path / "runs" / RUN)
    assert not log.complete
    assert kinds(log.entries) == ["reset", "observation"]


def test_an_error_end_holds_no_scores_and_the_scorer_is_not_called(tmp_path: Path) -> None:
    game = FakeGame()
    game.fail = "step"
    scorer = Counter()
    with pytest.raises(RuntimeError):
        play(game, record=recording(tmp_path), scorer=scorer)
    end = read_events(tmp_path / "runs" / RUN).entries[-1]
    assert (end.reason, end.scores, end.outcome) == ("error", None, None)
    assert scorer.seen == []


def test_a_scorer_that_fails_ends_the_run_with_an_error(tmp_path: Path) -> None:
    scorer = Counter()
    scorer.fail = True
    with pytest.raises(RuntimeError, match="score broke"):
        play(FakeGame(ends_at=10), record=recording(tmp_path), scorer=scorer)
    end = read_events(tmp_path / "runs" / RUN).entries[-1]
    assert (end.reason, end.message) == ("error", "RuntimeError: score broke")


class Wrong(Counter):
    """A fake scorer whose values do not fit its list of scores."""

    def score(self, observation: bytes) -> Sequence[int | float]:
        return [1]


def test_a_scorer_with_the_wrong_number_of_values_ends_the_run_with_an_error(
    tmp_path: Path,
) -> None:
    with pytest.raises(ValueError, match="gave 1 values for 2 scores"):
        play(FakeGame(ends_at=10), record=recording(tmp_path), scorer=Wrong())
    assert read_events(tmp_path / "runs" / RUN).entries[-1].reason == "error"


class Duplicate(Counter):
    def scores(self) -> Sequence[ScoreSpec]:
        return [ScoreSpec("step", Direction.HIGHER), ScoreSpec("step", Direction.LOWER)]


def test_a_scorer_whose_list_the_log_cannot_hold_is_refused_before_reset(tmp_path: Path) -> None:
    game = FakeGame(ends_at=10)
    with pytest.raises(ValueError, match="two scores are named 'step'"):
        play(game, record=recording(tmp_path), scorer=Duplicate())
    assert game.methods() == ["capabilities"]
    assert not (tmp_path / "runs").exists()


def test_a_run_that_is_not_recorded_still_has_scores() -> None:
    episode = play(FakeGame(ends_at=10))
    assert episode.folder is None
    assert episode.scores == scored(b"final 10")
