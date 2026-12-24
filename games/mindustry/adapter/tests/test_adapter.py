"""Unit tests for MindustryAdapter, against a stand-in bridge. None of them starts a server."""

from __future__ import annotations

import importlib.metadata
import json
from collections.abc import Mapping
from typing import Any

import pytest

from bulwark_core.adapter import (
    ActionResult,
    Adapter,
    Capabilities,
    EpisodeEndedError,
    Outcome,
    Seeded,
    StepResult,
)
from bulwark_mindustry import adapter, client, envelope
from bulwark_mindustry.adapter import MindustryAdapter
from bulwark_mindustry.scoring import MindustryScorer


def observation(tick: int, episode: int = 1) -> dict[str, Any]:
    """An observe result at `tick`, in the shape the protocol reference gives."""
    return {
        "tick": tick,
        "team": "sharded",
        "wave": {
            "number": 1,
            "countdown_ticks": 100,
            "counting": True,
            "coming": [{"number": 1 + i, "enemies": []} for i in range(client.COMING_WAVES)],
        },
        "core": {"block": "core-shard", "x": 5, "y": 5, "health": 1100.0, "items": {"copper": 9}},
        "buildings": [],
        "units": [],
        "episode": episode,
    }


def handed_out(tick: int) -> dict[str, Any]:
    """The same observation as the adapter hands it out, which has no `episode`."""
    result = observation(tick)
    del result["episode"]
    return result


def lost_at(tick: int) -> StepResult:
    """The result of a step whose game the wave team won at `tick`, with its final observation."""
    return StepResult(
        ended=True, observation=adapter.encode_observation(observation(tick)), outcome=Outcome.LOSS
    )


def remote_error(code: int, message: str = "It went wrong.") -> client.RemoteError:
    return client.RemoteError(1, envelope.ErrorObject(code, message, None))


class FakeGame:
    """A stand-in bridge that keeps a tick, like a paused game the bridge steps.

    `errors` queues an error for the next call of a method. `outcomes` queues the result of the
    next place, remove or rotate. `change_map` acts like the server's console loading a map: the
    game starts again at tick 0, in the next episode. A step, place, remove or rotate sent for
    another episode than the loaded one gets the map-ended error, as the plugin's do.
    `game_over_at` is the tick the game ends in, if it does: a step stops there and reports the
    game over, and a step after it runs no ticks, as the plugin's do.
    """

    def __init__(self) -> None:
        self.tick = 0
        self.calls: list[tuple[str, dict[str, Any] | None]] = []
        self.errors: dict[str, list[BaseException]] = {}
        self.outcomes: list[dict[str, Any]] = []
        self.step_overrun = 0
        self.game_over_at: int | None = None
        self.winner = "crux"
        self.closed = False
        self.episode = 0

    def call(self, method: str, params: Mapping[str, Any] | None = None) -> Any:
        self.calls.append((method, None if params is None else dict(params)))
        queued = self.errors.get(method)
        if queued:
            raise queued.pop(0)
        if method == "reset":
            assert params is not None
            self.tick = 0
            self.episode += 1
            self.game_over_at = None
            mode = params.get("settings", {}).get("mode", "survival")
            return {
                "map": params["map"],
                "seed": params["seed"],
                "settings": {"mode": mode},
                "observation": observation(0, self.episode),
            }
        if method == "step":
            assert params is not None
            if params["episode"] != self.episode:
                raise remote_error(client.MAP_ENDED, "The map changed.")
            target = self.tick + params["ticks"] + self.step_overrun
            over = self.game_over_at is not None and target >= self.game_over_at
            if self.game_over_at is not None and over:
                target = max(self.tick, self.game_over_at)
            self.tick = target
            return {"tick": self.tick, "game_over": over, "winner": self.winner if over else None}
        if method == "observe":
            return observation(self.tick, self.episode)
        assert method in ("place", "remove", "rotate"), method
        assert params is not None
        if params["episode"] != self.episode:
            raise remote_error(client.MAP_ENDED, "The map changed.")
        return self.outcomes.pop(0) if self.outcomes else {"accepted": True}

    def close(self) -> None:
        self.closed = True

    def change_map(self) -> None:
        self.tick = 0
        self.episode += 1

    def methods(self) -> list[str]:
        return [method for method, _ in self.calls]


@pytest.fixture
def game() -> FakeGame:
    return FakeGame()


@pytest.fixture
def started(game: FakeGame) -> MindustryAdapter:
    """An adapter whose episode has started on Fork."""
    mindustry = MindustryAdapter(game)
    mindustry.reset("Fork", 7, {})
    game.calls.clear()
    return mindustry


def act_json(value: Any) -> bytes:
    return json.dumps(value).encode("utf-8")


# ---- the interface ----


def test_the_adapter_fits_the_core_interface(game: FakeGame) -> None:
    fits: Adapter = MindustryAdapter(game)  # mypy checks the fit
    assert isinstance(fits, MindustryAdapter)


def test_the_adapter_is_registered_under_the_entry_point_group() -> None:
    entries = importlib.metadata.entry_points(group="bulwark.adapters", name="mindustry")
    assert [entry.value for entry in entries] == ["bulwark_mindustry.adapter:MindustryAdapter"]
    assert next(iter(entries)).load() is MindustryAdapter


def test_capabilities_say_the_game_pauses_steps_fixed_ticks_and_is_seeded(
    game: FakeGame,
) -> None:
    caps = MindustryAdapter(game).capabilities()
    assert caps == Capabilities(can_pause=True, fixed_step=True, seeded=Seeded.YES)
    assert game.calls == []


def test_close_closes_the_bridge(game: FakeGame) -> None:
    MindustryAdapter(game).close()
    assert game.closed


# ---- reset and observe ----


def test_reset_sends_the_map_seed_and_settings_and_returns_the_resolved_settings(
    game: FakeGame,
) -> None:
    first = MindustryAdapter(game).reset("Fork", 42, {"mode": "attack"})
    assert game.calls == [("reset", {"map": "Fork", "seed": 42, "settings": {"mode": "attack"}})]
    assert first.settings == {"mode": "attack"}
    assert json.loads(first.observation) == handed_out(0)


def test_reset_fills_in_the_default_mode(game: FakeGame) -> None:
    assert MindustryAdapter(game).reset("Fork", 1, {}).settings == {"mode": "survival"}


def test_a_reset_with_ground_hands_out_the_ground_and_an_observe_with_it_is_refused(
    game: FakeGame,
) -> None:
    ground = {"width": 1, "height": 1, "items": [], "tiles": "AQ=="}
    raw = {**handed_out(0), "ground": ground, "episode": 1}
    settings = {"mode": "survival", "ground": True}
    replies = {
        "reset": {"map": "Fork", "seed": 1, "settings": settings, "observation": raw},
        "observe": raw,
    }
    game.call = lambda method, params=None: replies[method]  # type: ignore[method-assign]
    mindustry = MindustryAdapter(game)
    first = mindustry.reset("Fork", 1, {"ground": True})
    assert first.settings == settings
    assert json.loads(first.observation) == {**handed_out(0), "ground": ground}
    assert MindustryScorer().score(first.observation) == (0, 1100.0)
    with pytest.raises(envelope.ProtocolError, match="must be an object with the members"):
        mindustry.observe()


def test_an_observation_is_compact_utf8_json_with_its_members_in_order(
    started: MindustryAdapter,
) -> None:
    expected = json.dumps(handed_out(0), separators=(",", ":"), ensure_ascii=False)
    assert started.observe() == expected.encode("utf-8")


def test_an_observation_keeps_a_name_outside_ascii_as_utf8(
    started: MindustryAdapter, game: FakeGame
) -> None:
    # A modded map can name a team outside ASCII. The bytes carry it as UTF-8, not as an escape.
    reply = observation(0)
    reply["team"] = "défense"
    game.call = lambda method, params=None: reply  # type: ignore[method-assign]
    assert '"team":"défense"'.encode() in started.observe()


def test_an_observation_with_a_number_json_cannot_hold_is_refused() -> None:
    # Python would write NaN, which is not JSON, and the agent could not read it.
    reply = observation(0)
    reply["wave"] = {"countdown": float("nan")}
    with pytest.raises(ValueError, match="not JSON compliant"):
        adapter.encode_observation(reply)


def test_observe_returns_the_state_after_a_step(started: MindustryAdapter, game: FakeGame) -> None:
    started.step(30)
    assert json.loads(started.observe())["tick"] == 30


def test_a_refused_reset_raises_and_leaves_no_episode(game: FakeGame) -> None:
    mindustry = MindustryAdapter(game)
    mindustry.reset("Fork", 1, {})
    game.errors["reset"] = [remote_error(envelope.INVALID_PARAMS, "No map named Nowhere.")]
    with pytest.raises(client.RemoteError):
        mindustry.reset("Nowhere", 1, {})
    with pytest.raises(EpisodeEndedError):
        mindustry.observe()
    assert mindustry.step(1) == StepResult(ended=True)


def test_reset_starts_a_new_episode_after_one_ended(
    started: MindustryAdapter, game: FakeGame
) -> None:
    game.errors["step"] = [remote_error(client.MAP_ENDED)]
    assert started.step(10).ended
    started.reset("Fork", 7, {})
    assert started.step(10) == StepResult(ended=False)
    assert json.loads(started.observe())["tick"] == 10


# ---- before the first reset ----


def test_before_the_first_reset_there_is_no_episode(game: FakeGame) -> None:
    mindustry = MindustryAdapter(game)
    with pytest.raises(EpisodeEndedError):
        mindustry.observe()
    with pytest.raises(EpisodeEndedError):
        mindustry.act([act_json({"type": "remove", "x": 1, "y": 2})])
    assert mindustry.step(1) == StepResult(ended=True)
    assert game.calls == []


# ---- step ----


def test_a_step_sends_its_count_as_ticks(started: MindustryAdapter, game: FakeGame) -> None:
    assert started.step(120) == StepResult(ended=False)
    assert game.calls == [("step", {"ticks": 120, "episode": 1})]


def test_a_count_over_the_bridge_limit_is_split(started: MindustryAdapter, game: FakeGame) -> None:
    count = 2 * client.MAX_STEP_TICKS + 5
    assert started.step(count) == StepResult(ended=False)
    assert game.calls == [
        ("step", {"ticks": client.MAX_STEP_TICKS, "episode": 1}),
        ("step", {"ticks": client.MAX_STEP_TICKS, "episode": 1}),
        ("step", {"ticks": 5, "episode": 1}),
    ]
    assert game.tick == count


def test_a_count_of_exactly_the_limit_is_one_request(
    started: MindustryAdapter, game: FakeGame
) -> None:
    started.step(client.MAX_STEP_TICKS)
    assert game.calls == [("step", {"ticks": client.MAX_STEP_TICKS, "episode": 1})]


@pytest.mark.parametrize("count", [0, -1, True, 1.0, "1"])
def test_a_count_that_is_not_a_whole_number_above_zero_is_refused(
    started: MindustryAdapter, game: FakeGame, count: Any
) -> None:
    with pytest.raises(ValueError, match="count"):
        started.step(count)
    assert game.calls == []


@pytest.mark.parametrize("code", [client.MAP_ENDED, client.NO_GAME])
def test_a_step_whose_map_ended_or_went_reports_ended(
    started: MindustryAdapter, game: FakeGame, code: int
) -> None:
    game.errors["step"] = [remote_error(code)]
    assert started.step(10) == StepResult(ended=True)


def test_a_map_that_ends_part_way_through_a_split_step_stops_the_split(
    started: MindustryAdapter, game: FakeGame
) -> None:
    game.errors["step"] = [remote_error(client.MAP_ENDED)]
    assert started.step(3 * client.MAX_STEP_TICKS) == StepResult(ended=True)
    assert game.methods() == ["step"]


def test_a_step_that_starts_on_a_new_map_reports_ended(
    started: MindustryAdapter, game: FakeGame
) -> None:
    started.step(100)
    game.change_map()
    game.tick = 500  # The new map is already past the episode's tick.
    game.calls.clear()
    assert started.step(100) == StepResult(ended=True)
    # The plugin refused the step for the old episode, and ran no tick on the new map.
    assert game.calls == [("step", {"ticks": 100, "episode": 1})]
    assert game.tick == 500


def test_a_tick_one_short_of_the_expected_tick_reports_ended(
    started: MindustryAdapter, game: FakeGame
) -> None:
    started.step(100)
    game.step_overrun = -1
    assert started.step(100) == StepResult(ended=True)
    # The episode is over for good, so the next step asks the bridge nothing.
    game.calls.clear()
    assert started.step(100) == StepResult(ended=True)
    assert game.calls == []


def test_a_tick_past_the_expected_tick_does_not_end_the_episode(
    started: MindustryAdapter, game: FakeGame
) -> None:
    # Another connection can step the same game. The map is still the episode's.
    game.step_overrun = 5
    assert started.step(100) == StepResult(ended=False)
    game.step_overrun = 0
    assert started.step(100) == StepResult(ended=False)


def test_once_ended_a_step_says_so_without_asking_the_bridge(
    started: MindustryAdapter, game: FakeGame
) -> None:
    game.errors["step"] = [remote_error(client.MAP_ENDED)]
    started.step(10)
    game.calls.clear()
    assert started.step(10) == StepResult(ended=True)
    with pytest.raises(EpisodeEndedError):
        started.observe()
    with pytest.raises(EpisodeEndedError):
        started.act([])
    assert game.calls == []


def test_another_error_from_a_step_raises_and_ends_the_episode(
    started: MindustryAdapter, game: FakeGame
) -> None:
    game.errors["step"] = [remote_error(envelope.INTERNAL_ERROR)]
    with pytest.raises(client.RemoteError):
        started.step(10)
    assert started.step(10) == StepResult(ended=True)


@pytest.mark.parametrize(
    "error", [TimeoutError("timed out"), envelope.ProtocolError("bad reply"), OSError("reset")]
)
def test_a_broken_connection_raises_and_ends_the_episode(
    started: MindustryAdapter, game: FakeGame, error: BaseException
) -> None:
    # The reply may still come later, so the connection is out of step and the adapter cannot
    # vouch for the episode any more.
    game.errors["observe"] = [error]
    with pytest.raises(type(error)):
        started.observe()
    with pytest.raises(EpisodeEndedError):
        started.observe()


# ---- a game over ----


def test_a_game_over_part_way_through_a_step_reports_ended(
    started: MindustryAdapter, game: FakeGame
) -> None:
    game.game_over_at = 40
    assert started.step(100) == lost_at(40)
    assert game.tick == 40
    assert game.methods() == ["step", "observe"]


def test_a_game_over_in_a_steps_last_tick_reports_ended(
    started: MindustryAdapter, game: FakeGame
) -> None:
    # The tick is the one the adapter expects, so only the game over flag can end the episode.
    game.game_over_at = 100
    assert started.step(100) == lost_at(100)


def test_a_step_after_the_game_ended_between_calls_reports_ended(
    started: MindustryAdapter, game: FakeGame
) -> None:
    # A game over in a paused frame, such as from the server's console, comes in no step. The
    # next step runs no ticks and reports it.
    started.step(100)
    game.game_over_at = 100
    assert started.step(50) == lost_at(100)
    assert game.tick == 100


def test_a_game_over_part_way_through_a_split_step_stops_the_split(
    started: MindustryAdapter, game: FakeGame
) -> None:
    game.game_over_at = client.MAX_STEP_TICKS
    assert started.step(3 * client.MAX_STEP_TICKS) == lost_at(client.MAX_STEP_TICKS)
    assert game.methods() == ["step", "observe"]


def test_once_the_game_is_over_the_adapter_asks_the_bridge_nothing_more(
    started: MindustryAdapter, game: FakeGame
) -> None:
    game.game_over_at = 10
    started.step(10)
    game.calls.clear()
    assert started.step(10) == StepResult(ended=True)
    with pytest.raises(EpisodeEndedError):
        started.observe()
    with pytest.raises(EpisodeEndedError):
        started.act([])
    assert game.calls == []


def test_a_game_over_won_by_the_agents_team_is_a_win(
    started: MindustryAdapter, game: FakeGame
) -> None:
    game.game_over_at = 10
    game.winner = "sharded"
    result = started.step(10)
    assert result.outcome is Outcome.WIN
    assert result.observation == adapter.encode_observation(observation(10))


def test_a_game_over_with_no_winner_has_no_outcome(
    started: MindustryAdapter, game: FakeGame
) -> None:
    # The plugin names derelict when no team is left, so no team won.
    game.game_over_at = 10
    game.winner = "derelict"
    result = started.step(10)
    assert result == StepResult(
        ended=True, observation=adapter.encode_observation(observation(10)), outcome=None
    )


def test_the_team_is_the_one_the_reset_observation_names(game: FakeGame) -> None:
    # The FakeGame always says sharded, so a reset that names another team turns its win into
    # a loss: the outcome follows the reset's team, not a fixed name.
    mindustry = MindustryAdapter(game)
    original = game.call

    def call(method: str, params: Mapping[str, Any] | None = None) -> Any:
        result = original(method, params)
        if method == "reset":
            result["observation"]["team"] = "malis"
        return result

    game.call = call  # type: ignore[method-assign]
    mindustry.reset("Fork", 7, {})
    game.game_over_at = 10
    game.winner = "sharded"
    assert mindustry.step(10).outcome is Outcome.LOSS


@pytest.mark.parametrize("code", [client.NO_GAME, client.MAP_ENDED])
def test_a_game_over_whose_map_went_before_the_final_observe_keeps_its_outcome(
    started: MindustryAdapter, game: FakeGame, code: int
) -> None:
    game.game_over_at = 10
    game.errors["observe"] = [remote_error(code)]
    assert started.step(10) == StepResult(ended=True, observation=None, outcome=Outcome.LOSS)
    with pytest.raises(EpisodeEndedError):
        started.observe()


def test_a_game_over_whose_map_changed_before_the_final_observe_has_no_observation(
    started: MindustryAdapter, game: FakeGame
) -> None:
    started.step(20)
    game.game_over_at = 20
    original = game.call

    def call(method: str, params: Mapping[str, Any] | None = None) -> Any:
        if method == "observe":
            game.change_map()
        return original(method, params)

    game.call = call  # type: ignore[method-assign]
    assert started.step(10) == StepResult(ended=True, observation=None, outcome=Outcome.LOSS)


def test_a_final_observe_behind_the_tick_the_game_ended_at_has_no_observation(
    started: MindustryAdapter, game: FakeGame
) -> None:
    # The game ended at tick 40, but the observe sees tick 10: another map loaded and ran on.
    game.game_over_at = 40
    original = game.call

    def call(method: str, params: Mapping[str, Any] | None = None) -> Any:
        if method == "observe":
            game.tick = 10
        return original(method, params)

    game.call = call  # type: ignore[method-assign]
    assert started.step(100) == StepResult(ended=True, observation=None, outcome=Outcome.LOSS)


def test_another_error_on_the_final_observe_raises_and_ends_the_episode(
    started: MindustryAdapter, game: FakeGame
) -> None:
    game.game_over_at = 10
    game.errors["observe"] = [remote_error(envelope.INTERNAL_ERROR)]
    with pytest.raises(client.RemoteError):
        started.step(10)
    game.calls.clear()
    with pytest.raises(EpisodeEndedError):
        started.observe()
    assert started.step(10) == StepResult(ended=True)
    assert game.calls == []


def test_a_broken_connection_on_the_final_observe_raises_and_ends_the_episode(
    started: MindustryAdapter, game: FakeGame
) -> None:
    game.game_over_at = 10
    game.errors["observe"] = [OSError("connection reset")]
    with pytest.raises(OSError, match="connection reset"):
        started.step(10)
    game.calls.clear()
    assert started.step(10) == StepResult(ended=True)
    assert game.calls == []


def test_a_map_that_ended_in_a_step_has_no_observation_or_outcome(
    started: MindustryAdapter, game: FakeGame
) -> None:
    game.errors["step"] = [remote_error(client.MAP_ENDED)]
    assert started.step(10) == StepResult(ended=True, observation=None, outcome=None)
    assert game.methods() == ["step"]


def test_a_reset_after_a_game_over_starts_a_new_episode(
    started: MindustryAdapter, game: FakeGame
) -> None:
    game.game_over_at = 10
    assert started.step(10).ended
    started.reset("Fork", 7, {})
    assert started.step(10) == StepResult(ended=False)


def test_a_malformed_step_reply_raises(started: MindustryAdapter, game: FakeGame) -> None:
    game.call = lambda method, params=None: {"tick": 10}  # type: ignore[method-assign]
    with pytest.raises(envelope.ProtocolError, match="step result"):
        started.step(10)


# ---- an episode that ends between calls ----


def test_observe_raises_once_the_map_changed_by_itself(
    started: MindustryAdapter, game: FakeGame
) -> None:
    started.step(100)
    game.change_map()
    with pytest.raises(EpisodeEndedError):
        started.observe()
    assert started.step(1) == StepResult(ended=True)


def test_observe_raises_when_no_map_is_loaded(started: MindustryAdapter, game: FakeGame) -> None:
    game.errors["observe"] = [remote_error(client.NO_GAME)]
    with pytest.raises(EpisodeEndedError):
        started.observe()


@pytest.mark.parametrize(
    "action",
    [
        {"type": "place", "block": "duo", "x": 1, "y": 2, "rotation": 0},
        {"type": "remove", "x": 1, "y": 2},
        {"type": "rotate", "x": 1, "y": 2, "rotation": 1},
    ],
    ids=["place", "remove", "rotate"],
)
def test_act_after_the_map_changed_is_refused_by_the_plugin_and_ends_the_episode(
    started: MindustryAdapter, game: FakeGame, action: dict[str, Any]
) -> None:
    started.step(100)
    game.change_map()
    game.calls.clear()
    with pytest.raises(EpisodeEndedError):
        started.act([act_json(action)])
    # One call, the action itself, with the episode the reset returned. No observe before it.
    assert game.calls == [
        (action["type"], {**{k: v for k, v in action.items() if k != "type"}, "episode": 1})
    ]
    assert started.step(1) == StepResult(ended=True)


def test_act_after_the_map_changed_sends_no_later_action(
    started: MindustryAdapter, game: FakeGame
) -> None:
    game.change_map()
    game.calls.clear()
    with pytest.raises(EpisodeEndedError):
        started.act(
            [
                act_json({"type": "remove", "x": 1, "y": 2}),
                act_json({"type": "remove", "x": 3, "y": 4}),
            ]
        )
    assert game.methods() == ["remove"]


def test_act_for_the_second_episode_carries_the_second_episode(
    started: MindustryAdapter, game: FakeGame
) -> None:
    started.reset("Fork", 7, {})
    game.calls.clear()
    assert started.act([act_json({"type": "remove", "x": 1, "y": 2})]) == [ActionResult("accepted")]
    assert game.calls == [("remove", {"x": 1, "y": 2, "episode": 2})]


def test_act_once_the_episode_ended_raises_without_a_bridge_call(
    started: MindustryAdapter, game: FakeGame
) -> None:
    game.errors["step"] = [remote_error(client.MAP_ENDED)]
    assert started.step(10).ended
    game.calls.clear()
    with pytest.raises(EpisodeEndedError):
        started.act([act_json({"type": "remove", "x": 1, "y": 2})])
    assert game.calls == []


def test_observe_raises_when_another_connection_reset_the_map_at_the_same_tick(
    started: MindustryAdapter, game: FakeGame
) -> None:
    # The tick alone cannot tell this: the new map is at tick 0, as the episode's map was.
    game.episode += 1
    with pytest.raises(EpisodeEndedError) as raised:
        started.observe()
    assert str(raised.value) == (
        "the game is in episode 2, not the reset's episode 1, so another map has loaded"
    )
    assert started.step(1) == StepResult(ended=True)


def test_act_raises_when_no_map_is_loaded_while_it_acts(
    started: MindustryAdapter, game: FakeGame
) -> None:
    game.errors["remove"] = [remote_error(client.NO_GAME)]
    with pytest.raises(EpisodeEndedError):
        started.act([act_json({"type": "remove", "x": 1, "y": 2})])


# ---- act ----


def test_act_sends_each_action_in_order_and_returns_each_result(
    started: MindustryAdapter, game: FakeGame
) -> None:
    game.outcomes = [
        {"accepted": True},
        {"accepted": False, "reason": "There is no building at (3, 4) to remove."},
        {"accepted": True},
    ]
    results = started.act(
        [
            act_json({"type": "place", "block": "duo", "x": 1, "y": 2, "rotation": 0}),
            act_json({"type": "remove", "x": 3, "y": 4}),
            act_json({"type": "rotate", "x": 5, "y": 6, "rotation": 3}),
        ]
    )
    assert results == [
        ActionResult("accepted"),
        ActionResult("refused", "There is no building at (3, 4) to remove."),
        ActionResult("accepted"),
    ]
    assert game.calls == [
        ("place", {"block": "duo", "x": 1, "y": 2, "rotation": 0, "episode": 1}),
        ("remove", {"x": 3, "y": 4, "episode": 1}),
        ("rotate", {"x": 5, "y": 6, "rotation": 3, "episode": 1}),
    ]


def test_act_with_no_actions_makes_no_bridge_call(
    started: MindustryAdapter, game: FakeGame
) -> None:
    assert started.act([]) == []
    assert game.calls == []


def test_an_action_the_pack_cannot_read_is_refused_and_the_rest_still_run(
    started: MindustryAdapter, game: FakeGame
) -> None:
    results = started.act([b"not json", act_json({"type": "remove", "x": 1, "y": 2})])
    assert results[0].status == "refused"
    assert results[0].reason
    assert results[1] == ActionResult("accepted")
    assert game.methods() == ["remove"]


def test_a_deeply_nested_action_is_refused_and_the_rest_still_run(
    started: MindustryAdapter,
) -> None:
    results = started.act([act_json({"type": "remove", "x": 1, "y": 1}), b"[" * 100_000])
    assert [result.status for result in results] == ["accepted", "refused"]


def test_an_action_the_plugin_finds_a_bad_value_in_is_refused_with_its_message(
    started: MindustryAdapter, game: FakeGame
) -> None:
    game.errors["place"] = [remote_error(envelope.INVALID_PARAMS, "No block is named laser.")]
    results = started.act(
        [act_json({"type": "place", "block": "laser", "x": 1, "y": 2, "rotation": 0})]
    )
    assert results == [ActionResult("refused", "No block is named laser.")]
    assert json.loads(started.observe())["tick"] == 0


@pytest.mark.parametrize("method", ["place", "remove", "rotate"])
def test_a_malformed_action_reply_names_its_message(
    started: MindustryAdapter, game: FakeGame, method: str
) -> None:
    params: dict[str, dict[str, Any]] = {
        "place": {"block": "duo", "rotation": 0},
        "rotate": {"rotation": 0},
        "remove": {},
    }
    game.outcomes = [{"accepted": "yes"}]
    with pytest.raises(envelope.ProtocolError, match=f"the {method} result"):
        started.act([act_json({"type": method, "x": 1, "y": 2, **params[method]})])


def test_another_error_from_an_action_raises(started: MindustryAdapter, game: FakeGame) -> None:
    game.errors["rotate"] = [remote_error(envelope.INTERNAL_ERROR)]
    with pytest.raises(client.RemoteError):
        started.act([act_json({"type": "rotate", "x": 1, "y": 2, "rotation": 1})])


# ---- reading an action ----


@pytest.mark.parametrize(
    ("value", "method", "params"),
    [
        (
            {"type": "place", "block": "duo", "x": 0, "y": 32767, "rotation": 3},
            "place",
            {"block": "duo", "x": 0, "y": 32767, "rotation": 3},
        ),
        ({"y": 9, "type": "remove", "x": 8}, "remove", {"x": 8, "y": 9}),
        (
            {"type": "rotate", "x": 1, "y": 2, "rotation": 2},
            "rotate",
            {"x": 1, "y": 2, "rotation": 2},
        ),
    ],
)
def test_an_action_decodes_to_its_bridge_message(
    value: dict[str, Any], method: str, params: dict[str, Any]
) -> None:
    assert adapter.decode_action(act_json(value)) == adapter.Command(method, params)


@pytest.mark.parametrize(
    ("data", "reason"),
    [
        (b"\xff", "UTF-8 JSON"),
        (b"{", "UTF-8 JSON"),
        (b"", "UTF-8 JSON"),
        (b'{"type": "remove", "x": NaN, "y": 2}', "UTF-8 JSON"),
        (b"[" * 100_000, "UTF-8 JSON"),
        (b"[" * 100_000 + b"]" * 100_000, "UTF-8 JSON"),
        (
            b'{"type": "remove", "x": ' + b"[" * 100_000 + b"]" * 100_000 + b', "y": 1}',
            "UTF-8 JSON",
        ),
        (b'{"type": "remove", "type": "remove", "x": 1, "y": 2}', "repeats the member type"),
        (b"[1, 2]", "a JSON object"),
        (b'"remove"', "a JSON object"),
        (b'{"x": 1, "y": 2}', "type must be one of place, remove, rotate"),
        (b'{"type": "jump", "x": 1, "y": 2}', "type must be one of place, remove, rotate"),
        (b'{"type": 3, "x": 1, "y": 2}', "type must be one of place, remove, rotate"),
        (b'{"type": ["remove"], "x": 1, "y": 2}', "type must be one of place, remove, rotate"),
        (b'{"type": "remove", "x": 1}', "remove action has the members type, x, y"),
        (b'{"type": "remove", "x": 1, "y": 2, "z": 3}', "remove action has the members type, x, y"),
        (
            b'{"type": "place", "x": 1, "y": 2, "rotation": 0}',
            "place action has the members type, block, x, y, rotation",
        ),
        (b'{"type": "remove", "x": 1.0, "y": 2}', "x must be an integer"),
        (b'{"type": "remove", "x": true, "y": 2}', "x must be an integer"),
        (b'{"type": "remove", "x": 1, "y": "2"}', "y must be an integer"),
        (b'{"type": "rotate", "x": 1, "y": 2, "rotation": null}', "rotation must be an integer"),
        (b'{"type": "place", "block": 7, "x": 1, "y": 2, "rotation": 0}', "block must be a name"),
        (b'{"type": "place", "block": "", "x": 1, "y": 2, "rotation": 0}', "block must be a name"),
    ],
)
def test_an_action_the_pack_cannot_read_is_refused_with_a_reason(data: bytes, reason: str) -> None:
    refusal = adapter.decode_action(data)
    assert isinstance(refusal, ActionResult)
    assert refusal.status == "refused"
    assert refusal.reason is not None
    assert reason in refusal.reason, refusal.reason


def test_an_action_that_is_not_bytes_is_refused() -> None:
    refusal = adapter.decode_action("{}")  # type: ignore[arg-type]
    assert refusal == ActionResult("refused", "An action must be bytes, got str.")


def test_a_value_out_of_range_is_left_for_the_plugin_to_refuse() -> None:
    # The plugin owns the ranges, and refuses with its own message, so the pack does not copy them.
    decoded = adapter.decode_action(act_json({"type": "remove", "x": -1, "y": 99999}))
    assert decoded == adapter.Command("remove", {"x": -1, "y": 99999})


# ---- splitting a step ----


@pytest.mark.parametrize(
    ("count", "limit", "chunks"),
    [
        (1, 10, [1]),
        (3, 1, [1, 1, 1]),
        (10, 10, [10]),
        (11, 10, [10, 1]),
        (25, 10, [10, 10, 5]),
        (30, 10, [10, 10, 10]),
    ],
)
def test_split_steps(count: int, limit: int, chunks: list[int]) -> None:
    assert list(adapter.split_steps(count, limit)) == chunks


@pytest.mark.parametrize("limit", [0, -1])
def test_split_steps_refuses_a_limit_below_one(limit: int) -> None:
    with pytest.raises(ValueError, match="limit"):
        next(adapter.split_steps(5, limit))


def test_split_steps_makes_each_request_only_when_asked() -> None:
    requests = adapter.split_steps(10**18, client.MAX_STEP_TICKS)
    assert next(requests) == client.MAX_STEP_TICKS
    assert next(requests) == client.MAX_STEP_TICKS
