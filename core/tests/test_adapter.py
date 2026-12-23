"""The adapter interface: the value types it returns, and a stand-in adapter that fits it."""

from collections.abc import Mapping, Sequence
from dataclasses import FrozenInstanceError
from types import MappingProxyType
from typing import Any

import pytest

from bulwark_core.adapter import (
    Adapter,
    Capabilities,
    EpisodeEndedError,
    Outcome,
    ResetResult,
    Seeded,
    StepResult,
)
from bulwark_core.events import ActionResult


def test_seeded_values_are_fixed() -> None:
    # Written out, so a renamed value fails here: a run record may store these strings.
    assert [member.value for member in Seeded] == ["yes", "no", "unmeasured"]


def test_capabilities_hold_what_they_are_given() -> None:
    caps = Capabilities(can_pause=True, fixed_step=True, seeded=Seeded.NO)
    assert caps.can_pause is True
    assert caps.fixed_step is True
    assert caps.seeded is Seeded.NO


def test_capabilities_take_false_too() -> None:
    caps = Capabilities(can_pause=False, fixed_step=False, seeded=Seeded.UNMEASURED)
    assert (caps.can_pause, caps.fixed_step) == (False, False)


@pytest.mark.parametrize("field", ["can_pause", "fixed_step"])
@pytest.mark.parametrize("value", [1, 0, "yes", None])
def test_capabilities_refuse_a_flag_that_is_not_a_bool(field: str, value: object) -> None:
    fields: dict[str, Any] = {"can_pause": True, "fixed_step": True, "seeded": Seeded.YES}
    fields[field] = value
    with pytest.raises(TypeError, match=field):
        Capabilities(**fields)


@pytest.mark.parametrize("value", ["no", True, False, None])
def test_capabilities_refuse_seeded_that_is_not_a_seeded_value(value: object) -> None:
    with pytest.raises(TypeError) as caught:
        Capabilities(can_pause=True, fixed_step=True, seeded=value)  # type: ignore[arg-type]
    assert str(caught.value) == f"seeded must be a Seeded value, got {value!r}"


def test_capabilities_are_frozen() -> None:
    caps = Capabilities(can_pause=True, fixed_step=True, seeded=Seeded.NO)
    with pytest.raises(FrozenInstanceError):
        caps.seeded = Seeded.YES  # type: ignore[misc]


def test_reset_result_holds_settings_and_the_first_observation() -> None:
    result = ResetResult(settings={"difficulty": "normal"}, observation=b'{"tick":0}')
    assert result.settings == {"difficulty": "normal"}
    assert result.observation == b'{"tick":0}'


def test_reset_result_takes_empty_settings_and_an_empty_observation() -> None:
    result = ResetResult(settings={}, observation=b"")
    assert (result.settings, result.observation) == ({}, b"")


@pytest.mark.parametrize("value", ["{}", bytearray(b"{}"), memoryview(b"{}"), None])
def test_reset_result_refuses_an_observation_that_is_not_bytes(value: object) -> None:
    with pytest.raises(TypeError, match="observation"):
        ResetResult(settings={}, observation=value)  # type: ignore[arg-type]


@pytest.mark.parametrize("value", [None, [("difficulty", "normal")], "difficulty"])
def test_reset_result_refuses_settings_that_are_not_a_mapping(value: object) -> None:
    with pytest.raises(TypeError, match="settings"):
        ResetResult(settings=value, observation=b"")  # type: ignore[arg-type]


def test_reset_result_refuses_a_setting_name_that_is_not_a_string() -> None:
    with pytest.raises(TypeError, match="setting name"):
        ResetResult(settings={"difficulty": "normal", 1: "x"}, observation=b"")  # type: ignore[dict-item]


def test_step_result_says_whether_the_episode_ended() -> None:
    assert StepResult(ended=True).ended is True
    assert StepResult(ended=False).ended is False


@pytest.mark.parametrize("value", [1, 0, "no", None])
def test_step_result_refuses_ended_that_is_not_a_bool(value: object) -> None:
    with pytest.raises(TypeError, match="ended"):
        StepResult(ended=value)  # type: ignore[arg-type]


def test_outcome_values_are_fixed() -> None:
    # Written out, so a renamed value fails here: a run's results may store these strings.
    assert [member.value for member in Outcome] == ["win", "loss"]


def test_a_step_that_did_not_end_carries_no_observation_or_outcome() -> None:
    result = StepResult(ended=False)
    assert (result.observation, result.outcome) == (None, None)


def test_an_ended_step_carries_the_final_observation_and_the_outcome() -> None:
    result = StepResult(ended=True, observation=b"last", outcome=Outcome.WIN)
    assert (result.observation, result.outcome) == (b"last", Outcome.WIN)
    assert StepResult(ended=True, observation=b"").observation == b""
    assert StepResult(ended=True).observation is None
    assert StepResult(ended=True).outcome is None


@pytest.mark.parametrize(
    "fields", [{"observation": b"x"}, {"outcome": Outcome.LOSS}, {"observation": b""}]
)
def test_a_step_that_did_not_end_refuses_an_observation_or_outcome(fields: Any) -> None:
    with pytest.raises(ValueError, match="only a step that ended"):
        StepResult(ended=False, **fields)


@pytest.mark.parametrize("value", ["text", bytearray(b"x"), 1])
def test_step_result_refuses_an_observation_that_is_not_bytes(value: object) -> None:
    with pytest.raises(TypeError, match="observation must be bytes or None"):
        StepResult(ended=True, observation=value)  # type: ignore[arg-type]


@pytest.mark.parametrize("value", ["win", 1, True])
def test_step_result_refuses_an_outcome_that_is_not_an_outcome(value: object) -> None:
    with pytest.raises(TypeError, match="outcome must be an Outcome or None"):
        StepResult(ended=True, outcome=value)  # type: ignore[arg-type]


class StandIn:
    """A stand-in game that holds a counter, and whose map ends at a set step.

    It acts the way a real game can: a step can stop early because the map ended, and the map
    can go away between two calls.
    """

    def __init__(self, map_ends_at: int) -> None:
        self.map_ends_at = map_ends_at
        self.steps = 0
        self.gone = False

    def capabilities(self) -> Capabilities:
        return Capabilities(can_pause=True, fixed_step=True, seeded=Seeded.NO)

    def reset(self, map: str, seed: int, settings: Mapping[str, Any]) -> ResetResult:
        self.steps, self.gone = 0, False
        resolved = {"difficulty": "normal", **settings}
        return ResetResult(settings=resolved, observation=self.observe())

    def observe(self) -> bytes:
        if self.gone:
            raise EpisodeEndedError("the game loaded another map")
        return str(self.steps).encode("ascii")

    def act(self, actions: Sequence[bytes]) -> list[ActionResult]:
        if self.gone:
            raise EpisodeEndedError("the game loaded another map")
        refused = ActionResult("refused", "empty")
        return [ActionResult("accepted") if action else refused for action in actions]

    def step(self, count: int) -> StepResult:
        if self.gone:
            return StepResult(ended=True)
        self.steps = min(self.steps + count, self.map_ends_at)
        return StepResult(ended=self.steps == self.map_ends_at)


def test_a_stand_in_adapter_fits_the_interface() -> None:
    adapter: Adapter = StandIn(map_ends_at=5)  # mypy checks the fit
    first = adapter.reset("map-a", 1, {})
    assert first.settings == {"difficulty": "normal"}
    assert first.observation == b"0"
    assert adapter.act([b"act-1", b""]) == [
        ActionResult("accepted"),
        ActionResult("refused", "empty"),
    ]
    assert adapter.step(3) == StepResult(ended=False)
    assert adapter.observe() == b"3"
    assert adapter.step(3) == StepResult(ended=True)  # the map ended after 2 of the 3 steps


def test_an_episode_that_ended_between_calls_raises_on_observe_and_act() -> None:
    adapter = StandIn(map_ends_at=100)
    adapter.reset("map-a", 1, {})
    adapter.gone = True
    with pytest.raises(EpisodeEndedError):
        adapter.observe()
    with pytest.raises(EpisodeEndedError):
        adapter.act([b"act-1"])


def test_a_step_after_the_episode_ended_between_calls_says_it_ended() -> None:
    adapter = StandIn(map_ends_at=100)
    adapter.reset("map-a", 1, {})
    adapter.gone = True
    assert adapter.step(1) == StepResult(ended=True)


def test_reset_result_keeps_its_own_read_only_copy_of_the_settings() -> None:
    settings: dict[str, Any] = {"difficulty": "normal"}
    result = ResetResult(settings=settings, observation=b"")
    settings["difficulty"] = "hard"
    settings["extra"] = 1
    assert result.settings == {"difficulty": "normal"}
    with pytest.raises(TypeError):
        result.settings["difficulty"] = "hard"  # type: ignore[index]


def test_reset_result_takes_any_mapping_of_settings() -> None:
    result = ResetResult(settings=MappingProxyType({"difficulty": "normal"}), observation=b"")
    assert result.settings == {"difficulty": "normal"}
