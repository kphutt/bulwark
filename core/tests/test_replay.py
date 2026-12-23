"""Tests for replaying a recorded run, on a fake game the loop records first."""

import importlib.metadata
import json
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from bulwark_core.adapter import (
    ActionResult,
    Capabilities,
    EpisodeEndedError,
    Outcome,
    ResetResult,
    Seeded,
    StepResult,
)
from bulwark_core.events import EventLogWriter, Score, read_events
from bulwark_core.lookup import FoundAdapter
from bulwark_core.loop import LoopSettings, Recording, run_episode
from bulwark_core.replay import Mismatch, Replay, ReplayError, replay_run
from bulwark_core.runs import RECORD_FILE, Distribution, installed_core, start_run
from bulwark_core.scoring import Direction, ScoreSpec

RUN = "20261129-120000-abc123"
COMMIT = "0123456789abcdef0123456789abcdef01234567"
CORE = Distribution("bulwark-core", "0.1.0")


class Game:
    """A seeded fake game: a counter a step advances, and an episode that ends at a set step.

    Each knob changes the game a replay meets, so a test can make it differ from the recording.
    """

    def __init__(
        self,
        ends_at: int | None = 30,
        *,
        outcome: Outcome | None = Outcome.WIN,
        final: bool = True,
        drift_at: int | None = None,
        refuse: bytes = b"bad",
        level: int = 1,
        can_pause: bool = True,
        seeded: Seeded = Seeded.YES,
        gone_at: int | None = None,
        interrupt: tuple[str, int] | None = None,
    ) -> None:
        self.ends_at = ends_at
        self.outcome = outcome
        self.final = final
        self.drift_at = drift_at
        self.refuse = refuse
        self.level = level
        self.can_pause = can_pause
        self.seeded = seeded
        self.gone_at = gone_at
        self.interrupt = interrupt
        self.steps = 0
        self.seed = 0
        self.calls: list[str] = []

    def capabilities(self) -> Capabilities:
        return Capabilities(can_pause=self.can_pause, fixed_step=True, seeded=self.seeded)

    def reset(self, map: str, seed: int, settings: Mapping[str, Any]) -> ResetResult:
        self.calls.append("reset")
        self.steps = 0
        self.seed = seed
        return ResetResult(settings={**settings, "level": self.level}, observation=self._view())

    def _view(self) -> bytes:
        drift = b" drift" if self.drift_at is not None and self.steps >= self.drift_at else b""
        return f"at {self.steps} seed {self.seed}".encode() + drift

    def _gone(self) -> None:
        if self.gone_at is not None and self.steps >= self.gone_at:
            raise EpisodeEndedError("another map loaded")

    def _interrupt(self, method: str) -> None:
        """Raise KeyboardInterrupt on the nth call of `method`, as a person pressing Ctrl-C."""
        if self.interrupt == (method, self.calls.count(method)):
            raise KeyboardInterrupt

    def observe(self) -> bytes:
        self.calls.append("observe")
        self._interrupt("observe")
        self._gone()
        return self._view()

    def act(self, actions: Sequence[bytes]) -> list[ActionResult]:
        self.calls.append("act")
        self._interrupt("act")
        self._gone()
        return [
            ActionResult("refused", "no") if a == self.refuse else ActionResult("accepted")
            for a in actions
        ]

    def step(self, count: int) -> StepResult:
        self.calls.append("step")
        self.steps += count
        if self.ends_at is not None and self.steps >= self.ends_at:
            self.steps = self.ends_at
            final = self._view() if self.final else None
            return StepResult(ended=True, observation=final, outcome=self.outcome)
        return StepResult(ended=False)


class Agent:
    """Sends a good action and a bad one at every decision, and none from step 20 on."""

    def decide(self, observation: bytes) -> Sequence[bytes]:
        step = int(observation.split()[1])
        return [] if step >= 20 else [b"good", b"bad"]


class Steps:
    def scores(self) -> Sequence[ScoreSpec]:
        return [ScoreSpec("step", Direction.HIGHER)]

    def score(self, observation: bytes) -> Sequence[int | float]:
        return [int(observation.split()[1])]


FOUND = FoundAdapter("fake", Distribution("bulwark-fake", "1.0"), Game)


def record(tmp_path: Path, game: Game, max_steps: int | None = None) -> Path:
    episode = run_episode(
        game,
        Agent(),
        scorer=Steps(),
        map="map-a",
        seed=7,
        settings={"speed": 2},
        loop=LoopSettings(steps_per_decision=10, max_steps=max_steps),
        record=Recording(
            runs_dir=tmp_path / "runs",
            found=FOUND,
            core=CORE,
            commit=COMMIT,
            diff=b"",
            run=RUN,
            clock=lambda: 0.0,
        ),
    )
    assert episode.folder is not None
    return episode.folder


def record_interrupted(tmp_path: Path, game: Game) -> Path:
    """Record a run that a person stops partway through a call, and return its folder."""
    with pytest.raises(KeyboardInterrupt):
        record(tmp_path, game)
    return tmp_path / "runs" / RUN


def replay(folder: Path, game: Game, **extra: Any) -> Replay:
    values: dict[str, Any] = {"found": FOUND, "core": CORE, **extra}
    return replay_run(game, folder, **values)


# ---- a replay that matches ----


def test_a_replay_of_a_version_1_record_matches(tmp_path: Path) -> None:
    folder = record(tmp_path, Game())
    path = folder / RECORD_FILE
    data = json.loads(path.read_text(encoding="utf-8"))
    del data["capabilities"]
    path.write_text(json.dumps({**data, "format": "bulwark-run/1"}), encoding="utf-8")
    assert replay(folder, Game()) == Replay(RUN, 13, None)


def test_a_replay_of_an_ended_run_matches_every_entry(tmp_path: Path) -> None:
    folder = record(tmp_path, Game())
    result = replay(folder, Game())
    assert result == Replay(RUN, 13, None)
    assert result.matches


def test_a_replay_of_a_stopped_run_matches(tmp_path: Path) -> None:
    folder = record(tmp_path, Game(ends_at=None), max_steps=25)
    assert replay(folder, Game(ends_at=None)).matches


def test_a_replay_resets_with_the_records_map_seed_and_resolved_settings(tmp_path: Path) -> None:
    folder = record(tmp_path, Game())
    game = Game()
    seen: list[tuple[str, int, dict[str, Any]]] = []
    original = game.reset

    def spy(map: str, seed: int, settings: Mapping[str, Any]) -> ResetResult:
        seen.append((map, seed, dict(settings)))
        return original(map, seed, settings)

    game.reset = spy  # type: ignore[method-assign]
    assert replay(folder, game).matches
    assert seen == [("map-a", 7, {"level": 1, "speed": 2})]


def test_a_run_whose_last_step_gives_no_final_observation_replays(tmp_path: Path) -> None:
    folder = record(tmp_path, Game(final=False))
    assert replay(folder, Game(final=False)).matches


def test_a_run_that_ended_between_two_calls_replays(tmp_path: Path) -> None:
    folder = record(tmp_path, Game(ends_at=None, gone_at=10))
    assert replay(folder, Game(ends_at=None, gone_at=10)).matches


# ---- a replay that differs ----


def test_an_observation_that_differs_is_the_first_mismatch(tmp_path: Path) -> None:
    folder = record(tmp_path, Game())
    result = replay(folder, Game(drift_at=20))
    assert not result.matches
    assert result.mismatch == Mismatch(
        9,
        "observation",
        "the observation differs from byte 12: the replay gave 18 bytes and the log holds 12",
    )
    assert result.checked == 9


def test_a_first_observation_that_differs_is_caught(tmp_path: Path) -> None:
    folder = record(tmp_path, Game())
    result = replay(folder, Game(drift_at=0))
    assert result.mismatch is not None
    assert (result.mismatch.seq, result.checked) == (1, 1)


def test_results_that_differ_are_a_mismatch(tmp_path: Path) -> None:
    folder = record(tmp_path, Game())
    result = replay(folder, Game(refuse=b"good"))
    assert result.mismatch is not None
    assert (result.mismatch.seq, result.mismatch.kind) == (3, "results")
    assert "refused" in result.mismatch.detail


def test_an_episode_that_ends_sooner_is_a_mismatch(tmp_path: Path) -> None:
    folder = record(tmp_path, Game(ends_at=None), max_steps=40)
    result = replay(folder, Game(ends_at=40))
    assert result.mismatch == Mismatch(
        14, "end", "the replay's episode ended, and the log's run was stopped"
    )


def test_an_episode_that_ends_sooner_with_actions_left_is_a_mismatch(tmp_path: Path) -> None:
    folder = record(tmp_path, Game())
    result = replay(folder, Game(ends_at=10))
    assert result.mismatch == Mismatch(
        6, "actions", "the log sends actions after the replay's episode ended"
    )


def test_an_episode_that_ends_sooner_between_calls_is_a_mismatch(tmp_path: Path) -> None:
    folder = record(tmp_path, Game(ends_at=None), max_steps=40)
    result = replay(folder, Game(ends_at=None, gone_at=20))
    assert result.mismatch == Mismatch(
        9, "observation", "the log holds an observation the replay did not give"
    )


def test_an_episode_that_ends_sooner_without_actions_is_a_mismatch(tmp_path: Path) -> None:
    folder = record(tmp_path, Game(ends_at=40))
    result = replay(folder, Game(ends_at=30))
    assert result.mismatch == Mismatch(12, "step", "the log steps after the replay's episode ended")


def test_an_observation_the_replay_did_not_give_is_a_mismatch(tmp_path: Path) -> None:
    folder = record(tmp_path, Game(ends_at=40))
    result = replay(folder, Game(ends_at=30, final=False))
    assert result.mismatch == Mismatch(
        11, "observation", "the log holds an observation the replay did not give"
    )


def test_an_episode_that_does_not_end_is_a_mismatch(tmp_path: Path) -> None:
    folder = record(tmp_path, Game())
    result = replay(folder, Game(ends_at=None))
    assert result.mismatch == Mismatch(
        12, "end", "the log's episode ended, and the replay's did not"
    )


def test_a_different_outcome_is_a_mismatch(tmp_path: Path) -> None:
    folder = record(tmp_path, Game(outcome=Outcome.WIN))
    result = replay(folder, Game(outcome=Outcome.LOSS))
    assert result.mismatch == Mismatch(
        12, "end", "the replay's outcome is loss, and the log's is win"
    )


def test_a_final_observation_the_log_lacks_is_a_mismatch(tmp_path: Path) -> None:
    folder = record(tmp_path, Game(final=False))
    result = replay(folder, Game(final=True))
    assert result.mismatch == Mismatch(
        11, "end", "the replay gave an observation the log has none of, before end"
    )


def test_settings_that_resolve_differently_are_a_mismatch(tmp_path: Path) -> None:
    folder = record(tmp_path, Game())
    game = Game(level=2)
    result = replay(folder, game)
    assert result.checked == 0
    assert result.mismatch is not None
    assert (result.mismatch.seq, result.mismatch.kind) == (None, "reset")
    assert game.calls == ["reset"]


# ---- runs a replay refuses ----


def test_a_replay_refuses_an_adapter_of_another_class(tmp_path: Path) -> None:
    folder = record(tmp_path, Game())

    class Other(Game):
        pass

    game = Other()
    with pytest.raises(ReplayError, match="not the Game found"):
        replay(folder, game)
    assert game.calls == []


def test_a_replay_refuses_another_pack_version(tmp_path: Path) -> None:
    folder = record(tmp_path, Game())
    other = FoundAdapter("fake", Distribution("bulwark-fake", "2.0"), Game)
    with pytest.raises(ReplayError, match="this checkout has"):
        replay(folder, Game(), found=other)


def test_a_replay_refuses_another_game_name(tmp_path: Path) -> None:
    folder = record(tmp_path, Game())
    other = FoundAdapter("other", Distribution("bulwark-fake", "1.0"), Game)
    with pytest.raises(ReplayError, match="this checkout has"):
        replay(folder, Game(), found=other)


def test_a_replay_refuses_another_core_version(tmp_path: Path) -> None:
    folder = record(tmp_path, Game())
    with pytest.raises(ReplayError, match="this checkout has"):
        replay(folder, Game(), core=Distribution("bulwark-core", "0.2.0"))


@pytest.mark.parametrize(
    ("game", "shown"),
    [
        (Game(can_pause=False), "can_pause=False"),
        (Game(seeded=Seeded.NO), "seeded=no"),
        (Game(seeded=Seeded.UNMEASURED), "seeded=unmeasured"),
    ],
)
def test_a_replay_refuses_a_game_it_cannot_expect_to_repeat(
    tmp_path: Path, game: Game, shown: str
) -> None:
    folder = record(tmp_path, Game())
    with pytest.raises(ReplayError, match=shown):
        replay(folder, game)
    assert game.calls == []


def write_folder(
    tmp_path: Path, settings: dict[str, Any], end: str | Callable[[EventLogWriter], None] | None
) -> Path:
    """Write a run folder by hand: a reset, the first observation, then `end`.

    `end` names the end entry to write, or is a function that writes the rest of the log.
    """
    folder, _ = start_run(
        tmp_path / "runs",
        run=RUN,
        game="fake",
        pack=FOUND.pack,
        core=CORE,
        map="map-a",
        seed=7,
        settings=settings,
        capabilities=Game().capabilities(),
        commit=COMMIT,
        diff=b"",
    )
    log = EventLogWriter(folder, clock=lambda: 0.0)
    log.reset()
    log.observation(b"at 0 seed 7")
    if callable(end):
        end(log)
    elif end == "error":
        log.end("error", "it broke")
    elif end == "stopped":
        log.end("stopped", None, scores=[Score("step", Direction.HIGHER, 0)])
    log.close()
    return folder


def test_a_replay_refuses_a_log_with_no_end(tmp_path: Path) -> None:
    folder = write_folder(tmp_path, {"adapter": {"level": 1}}, None)
    game = Game()
    with pytest.raises(ReplayError, match="no end entry"):
        replay(folder, game)
    assert game.calls == []


def test_a_replay_refuses_a_run_that_ended_in_an_error(tmp_path: Path) -> None:
    folder = write_folder(tmp_path, {"adapter": {"level": 1}}, "error")
    with pytest.raises(ReplayError, match="ended in an error"):
        replay(folder, Game())


def test_a_replay_refuses_a_record_with_no_adapter_settings(tmp_path: Path) -> None:
    folder = write_folder(tmp_path, {"level": 1}, "stopped")
    with pytest.raises(ReplayError, match=r"no settings\.adapter"):
        replay(folder, Game())


def test_a_hand_written_stopped_log_replays(tmp_path: Path) -> None:
    folder = write_folder(tmp_path, {"adapter": {"level": 1}}, "stopped")
    assert replay(folder, Game()).matches


STOPPED = [Score("step", Direction.HIGHER, 0)]


def test_a_log_that_resets_twice_is_a_mismatch(tmp_path: Path) -> None:
    def build(log: EventLogWriter) -> None:
        log.reset()
        log.end("stopped", None, scores=STOPPED)

    folder = write_folder(tmp_path, {"adapter": {"level": 1}}, build)
    assert replay(folder, Game()).mismatch == Mismatch(2, "reset", "a reset after the first entry")


def test_a_log_that_steps_with_no_results_is_a_mismatch(tmp_path: Path) -> None:
    def build(log: EventLogWriter) -> None:
        log.actions([b"good"])
        log.step(10)
        log.end("stopped", None, scores=STOPPED)

    folder = write_folder(tmp_path, {"adapter": {"level": 1}}, build)
    assert replay(folder, Game()).mismatch == Mismatch(
        3, "step", "act gave results the log has none of, before step"
    )


def test_a_log_that_ends_after_actions_with_no_results_is_a_mismatch(tmp_path: Path) -> None:
    def build(log: EventLogWriter) -> None:
        log.actions([b"good"])
        log.end("done", "the episode ended between two calls", scores=STOPPED)

    folder = write_folder(tmp_path, {"adapter": {"level": 1}}, build)
    assert replay(folder, Game()).mismatch == Mismatch(
        3, "end", "act gave results the log has none of, before end"
    )


def test_an_episode_that_ends_when_the_replay_acts_matches_a_log_that_ended_there(
    tmp_path: Path,
) -> None:
    def build(log: EventLogWriter) -> None:
        log.actions([b"good"])
        log.end("done", "the episode ended between two calls", scores=STOPPED)

    folder = write_folder(tmp_path, {"adapter": {"level": 1}}, build)
    assert replay(folder, Game(gone_at=0)).matches


def test_a_run_stopped_partway_through_act_replays(tmp_path: Path) -> None:
    folder = record_interrupted(tmp_path, Game(interrupt=("act", 2)))
    end = read_events(folder).entries[-1]
    assert (end.seq, end.reason) == (7, "stopped")
    assert read_events(folder).entries[-2].kind == "actions"
    assert replay(folder, Game()) == Replay(RUN, 8, None)


def test_a_run_stopped_partway_through_observe_replays(tmp_path: Path) -> None:
    folder = record_interrupted(tmp_path, Game(interrupt=("observe", 2)))
    end = read_events(folder).entries[-1]
    assert (end.seq, end.reason) == (9, "stopped")
    assert read_events(folder).entries[-2].kind == "step"
    assert replay(folder, Game()) == Replay(RUN, 10, None)


def test_a_run_stopped_partway_whose_replay_ended_is_still_a_mismatch(tmp_path: Path) -> None:
    folder = record_interrupted(tmp_path, Game(interrupt=("observe", 2)))
    assert replay(folder, Game(ends_at=20)).mismatch == Mismatch(
        9, "end", "the replay's episode ended, and the log's run was stopped"
    )


# ---- the core defaults to the installed distribution ----


def record_without_core(tmp_path: Path) -> Path:
    episode = run_episode(
        Game(),
        Agent(),
        scorer=Steps(),
        map="map-a",
        seed=7,
        settings={"speed": 2},
        loop=LoopSettings(steps_per_decision=10),
        record=Recording(runs_dir=tmp_path / "runs", found=FOUND, commit=COMMIT, diff=b"", run=RUN),
    )
    assert episode.folder is not None
    return episode.folder


def test_a_recording_with_no_core_writes_the_installed_core(tmp_path: Path) -> None:
    folder = record_without_core(tmp_path)
    core = json.loads((folder / RECORD_FILE).read_text(encoding="utf-8"))["core"]
    assert core == {
        "name": "bulwark-core",
        "version": importlib.metadata.version("bulwark-core"),
    }


def test_a_replay_with_no_core_matches_a_run_recorded_with_no_core(tmp_path: Path) -> None:
    folder = record_without_core(tmp_path)
    assert replay_run(Game(), folder, found=FOUND).matches


def test_a_replay_with_no_core_refuses_a_run_of_another_core_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = record(tmp_path, Game())
    other = SimpleNamespace(version="0.0.1", metadata={"Name": "bulwark-core"})
    monkeypatch.setattr(importlib.metadata, "distribution", lambda name: other)
    with pytest.raises(ReplayError, match="this checkout has"):
        replay_run(Game(), folder, found=FOUND)


def test_the_installed_core_is_read_each_time_it_is_used(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = SimpleNamespace(version="9.9.9", metadata={"Name": "bulwark-core"})
    monkeypatch.setattr(importlib.metadata, "distribution", lambda name: fake)
    assert installed_core() == Distribution("bulwark-core", "9.9.9")
    folder = record_without_core(tmp_path)
    assert json.loads((folder / RECORD_FILE).read_text(encoding="utf-8"))["core"] == {
        "name": "bulwark-core",
        "version": "9.9.9",
    }
    assert replay_run(Game(), folder, found=FOUND).matches
