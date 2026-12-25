"""Unit tests for the repeat measurement's pure logic. None of them starts a server."""

from __future__ import annotations

import hashlib
from typing import Any

import pytest

from bulwark_mindustry import adapter, benchmark, client, envelope, repeat
from bulwark_mindustry.repeat import Action, Divergence, Run, Step


def observation(
    tick: int, x: float = 3.5, health: float = 150.0, episode: int = 1
) -> dict[str, Any]:
    return {
        "tick": tick,
        "team": "sharded",
        "units": [
            {"type": "dagger", "x": x, "y": 20.0, "health": health, "team": "crux"},
            {"type": "flare", "x": 9.0, "y": 21.0, "health": 70.0, "team": "crux"},
        ],
        "episode": episode,
    }


def step(tick: int, places: tuple[Any, ...] = (), **changes: Any) -> Step:
    value = repeat.without_episode(observation(tick, **changes))
    return Step(tick, places, value, repeat.digest(value))


def run(*steps: Step) -> Run:
    return Run(seed=1, steps=steps, ended=None)


def test_canonical_bytes_have_no_spaces_and_keep_member_order() -> None:
    assert repeat.canonical({"b": 1, "a": [1.5, "é"]}) == '{"b":1,"a":[1.5,"é"]}'.encode()


def test_digest_is_the_sha256_of_the_canonical_bytes() -> None:
    value = {"tick": 3}
    assert repeat.digest(value) == hashlib.sha256(b'{"tick":3}').hexdigest()


def test_digest_tells_member_order_apart() -> None:
    assert repeat.digest({"x": 1, "y": 2}) != repeat.digest({"y": 2, "x": 1})


def test_a_value_that_is_not_a_finite_number_is_refused() -> None:
    # The plugin never writes one, so one here means the reply was not read as the plugin wrote it.
    with pytest.raises(ValueError, match="JSON compliant"):
        repeat.canonical({"health": float("nan")})


def test_digest_tells_an_integer_from_a_float() -> None:
    assert repeat.digest({"health": 1}) != repeat.digest({"health": 1.0})


def test_equal_values_have_no_differences() -> None:
    assert list(repeat.differences(observation(5), observation(5))) == []


def test_differences_name_each_field_by_its_path() -> None:
    left, right = observation(5), observation(5, x=3.75, health=140.0)
    assert list(repeat.differences(left, right)) == ["units[0].x", "units[0].health"]


def test_lists_of_different_lengths_name_the_length_then_the_shared_entries() -> None:
    left, right = observation(5), observation(5, x=4.0)
    right["units"].pop()
    assert list(repeat.differences(left, right)) == ["units.length", "units[0].x"]


def test_objects_with_different_members_name_the_object() -> None:
    assert list(repeat.differences({"a": {"x": 1}}, {"a": {"y": 1}})) == ["a"]
    assert list(repeat.differences({"x": 1}, {"y": 1})) == ["."]


def test_objects_with_the_same_members_in_another_order_name_the_object() -> None:
    assert list(repeat.differences({"a": {"x": 1, "y": 2}}, {"a": {"y": 2, "x": 1}})) == ["a"]


def test_a_type_change_is_a_difference_even_when_the_values_compare_equal() -> None:
    assert list(repeat.differences({"h": 1}, {"h": 1.0})) == ["h"]
    assert list(repeat.differences({"h": True}, {"h": 1})) == ["h"]


def test_runs_with_the_same_steps_repeat() -> None:
    assert repeat.first_divergence(run(step(0), step(10)), run(step(0), step(10))) is None


def test_the_first_differing_step_is_reported_with_its_fields() -> None:
    left = run(step(0), step(10), step(20, x=5.0), step(30, x=6.0))
    right = run(step(0), step(10), step(20, x=5.5), step(30, x=7.0))
    assert repeat.first_divergence(left, right) == Divergence(
        step=2, tick=20, fields=("units[0].x",)
    )


def test_a_differing_place_reply_is_a_divergence() -> None:
    accepted, refused = {"accepted": True}, {"accepted": False, "reason": "No."}
    left = run(step(0), step(10, (accepted,)))
    right = run(step(0), step(10, (refused,)))
    expected = Divergence(step=1, tick=10, fields=("places[0]",))
    assert repeat.first_divergence(left, right) == expected


def test_a_run_that_stops_early_differs_at_the_first_step_it_lacks() -> None:
    left = run(step(0), step(10), step(20))
    right = run(step(0), step(10))
    assert repeat.first_divergence(left, right) == Divergence(
        step=2, tick=20, fields=("steps.length",)
    )
    assert repeat.first_divergence(right, left) == Divergence(
        step=2, tick=20, fields=("steps.length",)
    )


def test_the_fields_listed_are_capped() -> None:
    left = {"units": [{"x": i} for i in range(5)]}
    right = {"units": [{"x": i + 1} for i in range(5)]}
    a = Run(1, (Step(0, (), left, repeat.digest(left)),), None)
    b = Run(1, (Step(0, (), right, repeat.digest(right)),), None)
    divergence = repeat.first_divergence(a, b, limit=2)
    assert divergence is not None
    assert divergence.fields == ("units[0].x", "units[1].x")


def test_the_schedule_covers_every_tick_in_steps_of_the_given_length() -> None:
    assert repeat.schedule([], 25, 10) == [(0, 10), (10, 10), (20, 5)]


def test_the_schedule_ends_a_step_at_each_actions_tick() -> None:
    actions = [Action(0, "duo", 1, 1, 0), Action(15, "duo", 2, 2, 0), Action(15, "duo", 3, 3, 0)]
    assert repeat.schedule(actions, 30, 10) == [(0, 10), (10, 5), (15, 10), (25, 5)]


def test_the_schedule_ignores_an_action_at_or_past_the_end() -> None:
    actions = [Action(30, "duo", 1, 1, 0), Action(45, "duo", 2, 2, 0)]
    assert repeat.schedule(actions, 30, 10) == [(0, 10), (10, 10), (20, 10)]


@pytest.mark.parametrize(("ticks", "step_ticks"), [(0, 10), (10, 0)])
def test_the_schedule_refuses_lengths_below_one(ticks: int, step_ticks: int) -> None:
    with pytest.raises(ValueError, match="at least 1"):
        repeat.schedule([], ticks, step_ticks)


def test_the_default_actions_start_at_ticks_the_schedule_stops_at() -> None:
    starts = {start for start, _ in repeat.schedule(repeat.ACTIONS, repeat.TICKS, 60)}
    assert {a.tick for a in repeat.ACTIONS} <= starts


def test_lookup_follows_a_path_from_differences() -> None:
    value = observation(5)
    assert repeat.lookup(value, "units[0].x") == 3.5
    assert repeat.lookup(value, "units.length") == 2
    assert repeat.lookup(value, ".") is value
    assert repeat.lookup(value, "units[7].x") is None
    assert repeat.lookup(value, "wave") is None


def test_a_report_says_where_two_runs_differ_and_shows_both_values() -> None:
    left = run(step(0), step(10, x=1.0))
    right = run(step(0), step(10, x=2.0))
    assert repeat.describe("seed 1", left, right) == (
        "seed 1: differ first at step 1 (tick 10) of 2 and 2\n  units[0].x: 1.0 against 2.0"
    )


def test_a_report_on_a_differing_place_shows_both_replies() -> None:
    left = run(step(0), step(10, ({"accepted": True},)))
    right = run(step(0), step(10, ({"accepted": False, "reason": "No."},)))
    assert repeat.describe("s", left, right).splitlines()[1] == (
        '  places[0]: {"accepted": true} against {"accepted": false, "reason": "No."}'
    )


def test_a_report_on_a_shorter_run_says_it_has_no_more_steps() -> None:
    left = run(step(0), step(10))
    right = Run(seed=1, steps=(step(0),), ended="step at tick 0: The map ended.")
    assert repeat.describe("s", left, right).splitlines() == [
        "s: differ first at step 1 (tick 10) of 2 and 1",
        "  every step both runs have is identical, but one run ended early: "
        "step at tick 0: The map ended.",
    ]


def test_runs_that_repeat_get_one_line() -> None:
    left = run(step(0), step(10))
    assert repeat.describe("seed 1", left, left) == "seed 1: repeat, 2 steps identical"


def test_a_summary_says_how_far_a_run_got_and_when_it_lost_its_core() -> None:
    first = {
        "tick": 0,
        "team": "sharded",
        "wave": {"number": 1},
        "core": {"block": "core-shard"},
        "buildings": [{"block": "duo", "team": "sharded"}, {"block": "wall", "team": "crux"}],
        "units": [{"team": "crux"}, {"team": "crux"}, {"team": "sharded"}],
    }
    later = {**first, "tick": 30, "wave": {"number": 2}, "core": None, "units": [{"team": "crux"}]}
    steps = (Step(0, (), first, ""), Step(30, (), later, ""))
    assert repeat.summary(Run(seed=4, steps=steps, ended="the map ended")) == (
        "seed 4: 2 steps to tick 30, wave 2, most enemies at once 2, own blocks at the end "
        "['duo'], core lost by tick 30, ended early: the map ended"
    )
    over = Run(seed=4, steps=steps, ended=None, over="game over at tick 30, won by crux")
    assert repeat.summary(over) == (
        "seed 4: 2 steps to tick 30, wave 2, most enemies at once 2, own blocks at the end "
        "['duo'], core lost by tick 30, game over at tick 30, won by crux"
    )


def test_runs_that_both_end_early_at_the_same_step_are_not_a_repeat() -> None:
    left = Run(seed=1, steps=(step(0),), ended="step at tick 0: out of range")
    right = Run(seed=1, steps=(step(0),), ended="step at tick 0: out of range")
    assert repeat.first_divergence(left, right) is None
    assert not repeat.repeats(left, right)
    assert repeat.describe("s", left, right) == (
        "s: 1 steps identical, but no answer, as the runs ended early: step at tick 0: out of range"
    )


def test_a_run_that_ended_early_is_not_a_repeat_even_with_the_same_steps() -> None:
    whole = run(step(0))
    stopped = Run(seed=1, steps=(step(0),), ended="the map ended")
    assert not repeat.repeats(whole, stopped)
    assert not repeat.repeats(stopped, whole)


def test_runs_that_reach_the_end_with_the_same_steps_repeat() -> None:
    assert repeat.repeats(run(step(0), step(10)), run(step(0), step(10)))
    assert not repeat.repeats(run(step(0), step(10)), run(step(0), step(10, x=9.0)))


@pytest.mark.parametrize(
    ("repeated", "differ", "line"),
    [
        ([True, True], False, "every pair repeats"),
        ([True, False], True, "some pairs differ"),
        ([False, False], True, "some pairs differ"),
        (
            [True, False],
            False,
            "no pair differs, but some runs ended early, so this is not a full answer",
        ),
        ([], False, "no pairs to compare: give more than one run or server"),
    ],
)
def test_the_verdict_counts_only_full_repeats(
    repeated: list[bool], differ: bool, line: str
) -> None:
    assert repeat.verdict(repeated, differ) == line


class FakeBridge:
    """Answers place, step and observe as the plugin would, with the ticks a test chooses."""

    def __init__(
        self,
        step_ticks: list[int],
        observe_ticks: list[int],
        id_shift: int = 0,
        game_over_tick: int | None = None,
    ) -> None:
        self.step_ticks = step_ticks
        self.observe_ticks = observe_ticks
        self.id_shift = id_shift
        self.game_over_tick = game_over_tick
        self.sent: list[tuple[int, str]] = []
        self.params: list[Any] = []
        self.next_id = 0
        self.episode = 1

    def call(self, method: str, params: Any = None) -> Any:
        assert method == "reset"
        return {"observation": observation(0, episode=self.episode)}

    def send_request(self, method: str, params: Any = None) -> int:
        self.sent.append((self.next_id, method))
        self.params.append(params)
        self.next_id += 1
        return self.next_id - 1

    def read_reply(self) -> envelope.Reply:
        request_id, method = self.sent.pop(0)
        if method == "place":
            result: Any = {"accepted": True}
        elif method == "step":
            tick = self.step_ticks.pop(0)
            over = tick == self.game_over_tick
            result = {"tick": tick, "game_over": over, "winner": "crux" if over else None}
        else:
            result = observation(self.observe_ticks.pop(0), episode=self.episode)
        return envelope.Reply(id=request_id + self.id_shift, result=result, error=None)


def test_a_run_observes_after_every_step_and_places_each_action_at_its_tick() -> None:
    bridge = FakeBridge([10, 20, 30], [10, 20, 30])
    actions = [Action(0, "duo", 1, 1, 0), Action(10, "duo", 2, 2, 0), Action(10, "duo", 3, 3, 0)]
    played = repeat.play(bridge, "Fork", 1, actions, 30, 10)  # type: ignore[arg-type]
    assert played.ended is None
    assert [s.tick for s in played.steps] == [0, 10, 20, 30]
    assert [len(s.places) for s in played.steps] == [0, 1, 2, 0]


def test_a_reply_to_the_wrong_request_is_refused() -> None:
    bridge = FakeBridge([10], [10], id_shift=1)
    with pytest.raises(envelope.ProtocolError, match="expected the reply to request"):
        repeat.play(bridge, "Fork", 1, [], 10, 10)  # type: ignore[arg-type]


def test_a_run_stops_when_a_step_ends_on_another_map() -> None:
    bridge = FakeBridge([10, 3], [10, 3])
    played = repeat.play(bridge, "Fork", 1, [], 30, 10)  # type: ignore[arg-type]
    assert [s.tick for s in played.steps] == [0, 10]
    assert played.ended == "step at tick 10 ended at tick 3"


def test_a_run_ends_at_a_game_over_with_that_steps_observation() -> None:
    # The game ends in the step's last tick, so only the game over flag stops the run.
    bridge = FakeBridge([10, 20], [10, 20], game_over_tick=20)
    played = repeat.play(bridge, "Fork", 1, [], 30, 10)  # type: ignore[arg-type]
    assert [s.tick for s in played.steps] == [0, 10, 20]
    assert played.ended is None
    assert played.over == "game over at tick 20, won by crux"


def test_a_game_over_before_a_steps_last_tick_ends_the_run_at_that_tick() -> None:
    bridge = FakeBridge([10, 15], [10, 15], game_over_tick=15)
    played = repeat.play(bridge, "Fork", 1, [], 30, 10)  # type: ignore[arg-type]
    assert [s.tick for s in played.steps] == [0, 10, 15]
    assert played.ended is None
    assert played.over == "game over at tick 15, won by crux"


def test_a_game_over_whose_observe_is_of_another_tick_stops_the_run_early() -> None:
    bridge = FakeBridge([10, 15], [10, 2], game_over_tick=15)
    played = repeat.play(bridge, "Fork", 1, [], 30, 10)  # type: ignore[arg-type]
    assert [s.tick for s in played.steps] == [0, 10]
    assert played.ended == "the observe after tick 15 was of another tick"
    assert played.over is None


def test_runs_that_end_in_the_same_game_over_repeat() -> None:
    over = "game over at tick 10, won by crux"
    left = Run(seed=1, steps=(step(0), step(10)), ended=None, over=over)
    right = Run(seed=1, steps=(step(0), step(10)), ended=None, over=over)
    assert repeat.first_divergence(left, right) is None
    assert repeat.repeats(left, right)
    assert repeat.describe("s", left, right) == (
        "s: repeat, 2 steps identical, to the game over at tick 10, won by crux"
    )


def test_runs_with_the_same_steps_but_another_game_over_differ_at_the_last_step() -> None:
    left = Run(
        seed=1, steps=(step(0), step(10)), ended=None, over="game over at tick 10, won by crux"
    )
    right = run(step(0), step(10))
    assert repeat.first_divergence(left, right) == Divergence(
        step=1, tick=10, fields=("game_over",)
    )
    assert not repeat.repeats(left, right)
    assert repeat.differ_in_a_shared_step(left, right)
    assert repeat.describe("s", left, right) == (
        "s: differ first at step 1 (tick 10) of 2 and 2\n"
        '  game_over: "game over at tick 10, won by crux" against null'
    )


def test_a_run_stops_when_an_observe_is_of_another_tick() -> None:
    bridge = FakeBridge([10, 20], [10, 2])
    played = repeat.play(bridge, "Fork", 1, [], 30, 10)  # type: ignore[arg-type]
    assert [s.tick for s in played.steps] == [0, 10]
    assert played.ended == "the observe after tick 20 was of another tick"


def test_runs_that_match_on_every_shared_step_but_end_at_different_steps_have_no_answer() -> None:
    left = Run(seed=1, steps=(step(0), step(30)), ended="step at tick 30 ended at tick 3")
    right = Run(
        seed=1, steps=(step(0), step(30), step(60)), ended="step at tick 60 ended at tick 2"
    )
    assert not repeat.differ_in_a_shared_step(left, right)
    assert not repeat.repeats(left, right)
    differ = repeat.differ_in_a_shared_step(left, right)
    assert repeat.verdict([repeat.repeats(left, right)], differ) == (
        "no pair differs, but some runs ended early, so this is not a full answer"
    )


def test_runs_that_differ_at_a_shared_step_differ_even_when_one_ends_early() -> None:
    left = Run(seed=1, steps=(step(0), step(30, x=1.0)), ended="the map ended")
    right = run(step(0), step(30, x=2.0), step(60))
    assert repeat.differ_in_a_shared_step(left, right)
    assert not repeat.differ_in_a_shared_step(right, right)


def test_a_run_sends_the_resets_episode_with_each_place_and_step() -> None:
    bridge = FakeBridge([10], [10])
    bridge.episode = 7
    repeat.play(bridge, "Fork", 1, [Action(0, "duo", 1, 1, 0)], 10, 10)  # type: ignore[arg-type]
    assert bridge.params[0] == {"block": "duo", "x": 1, "y": 1, "rotation": 0, "episode": 7}
    assert bridge.params[1] == {"ticks": 10, "episode": 7}


def test_a_run_leaves_the_episode_out_of_each_observation_it_keeps() -> None:
    bridge = FakeBridge([10], [10])
    played = repeat.play(bridge, "Fork", 1, [], 10, 10)  # type: ignore[arg-type]
    assert all("episode" not in s.observation for s in played.steps)
    assert [s.digest for s in played.steps] == [repeat.digest(s.observation) for s in played.steps]


def test_two_runs_on_different_episodes_of_one_game_do_not_diverge() -> None:
    first, second = FakeBridge([10], [10]), FakeBridge([10], [10])
    second.episode = 2
    left = repeat.play(first, "Fork", 1, [], 10, 10)  # type: ignore[arg-type]
    right = repeat.play(second, "Fork", 1, [], 10, 10)  # type: ignore[arg-type]
    assert [s.digest for s in left.steps] == [s.digest for s in right.steps]
    assert repeat.first_divergence(left, right) is None


def test_without_episode_drops_only_that_member_and_keeps_the_order() -> None:
    assert list(repeat.without_episode({"tick": 1, "episode": 2, "units": []})) == ["tick", "units"]
    assert repeat.without_episode([1]) == [1]


def test_serving_runs_connects_with_the_adapters_step_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    opened: list[tuple[int, float]] = []
    stopped: list[str] = []

    def connect(port: int, timeout: float) -> Any:
        opened.append((port, timeout))
        raise ConnectionRefusedError

    # Not the constant's own value, so a copy of the number in repeat.py would show.
    monkeypatch.setattr(repeat, "STEP_READ_TIMEOUT_SECONDS", 7.5)
    monkeypatch.setattr(benchmark, "_start", lambda map_name: (map_name, []))
    monkeypatch.setattr(benchmark, "_wait_for_port", lambda process, log: 6_999)
    monkeypatch.setattr(benchmark, "_stop", stopped.append)
    monkeypatch.setattr(client.BridgeClient, "connect", connect)
    with pytest.raises(ConnectionRefusedError):
        repeat.serve_runs("Fork", [1], 1, 60, 30)
    assert opened == [(6_999, 7.5)]
    assert stopped == ["Fork"]


def test_the_step_timeout_is_the_adapters() -> None:
    assert vars(repeat)["STEP_READ_TIMEOUT_SECONDS"] is adapter.STEP_READ_TIMEOUT_SECONDS
