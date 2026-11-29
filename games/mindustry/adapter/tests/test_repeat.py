"""Unit tests for the repeat measurement's pure logic. None of them starts a server."""

from __future__ import annotations

import hashlib
from typing import Any

import pytest

from bulwark_mindustry import repeat
from bulwark_mindustry.repeat import Action, Divergence, Run, Step


def observation(tick: int, x: float = 3.5, health: float = 150.0) -> dict[str, Any]:
    return {
        "tick": tick,
        "team": "sharded",
        "units": [
            {"type": "dagger", "x": x, "y": 20.0, "health": health, "team": "crux"},
            {"type": "flare", "x": 9.0, "y": 21.0, "health": 70.0, "team": "crux"},
        ],
    }


def step(tick: int, places: tuple[Any, ...] = (), **changes: Any) -> Step:
    value = observation(tick, **changes)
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
