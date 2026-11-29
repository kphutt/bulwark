"""Unit tests for the Mindustry scorer. None of them starts a server."""

import json
from typing import Any

import pytest

from bulwark_core.scoring import Direction, Scorer, ScoreSpec, check_specs
from bulwark_mindustry import envelope
from bulwark_mindustry.adapter import encode_observation
from bulwark_mindustry.scoring import SCORES, MindustryScorer

from .test_observation import sample


def observation(**changes: Any) -> bytes:
    """A sample observation as the adapter hands it out, with the wave number or core changed."""
    result = sample()
    if "number" in changes:
        number = changes["number"]
        result["wave"]["number"] = number
        for i, wave in enumerate(result["wave"]["coming"]):
            wave["number"] = number + i
    if "core" in changes:
        result["core"] = changes["core"]
        if changes["core"] is None:
            result["buildings"] = [b for b in result["buildings"] if b["block"] != "core-shard"]
    return encode_observation(result)


def test_the_scorer_lists_waves_then_core_health_both_higher_is_better() -> None:
    scorer: Scorer = MindustryScorer()  # mypy checks the fit
    assert tuple(scorer.scores()) == (
        ScoreSpec("waves_survived", Direction.HIGHER),
        ScoreSpec("core_health", Direction.HIGHER),
    )
    assert check_specs(scorer.scores()) == SCORES


@pytest.mark.parametrize(("number", "survived"), [(1, 0), (2, 1), (31, 30)])
def test_waves_survived_is_the_wave_number_minus_one(number: int, survived: int) -> None:
    assert MindustryScorer().score(observation(number=number))[0] == survived


def test_core_health_is_the_cores_health() -> None:
    assert tuple(MindustryScorer().score(observation(number=4))) == (3, 1100.0)
    core = {**sample()["core"], "health": 37.5}
    assert MindustryScorer().score(observation(core=core))[1] == 37.5


def test_core_health_is_zero_with_no_core() -> None:
    scores = MindustryScorer().score(observation(core=None))
    assert tuple(scores) == (0, 0.0)
    assert isinstance(scores[1], float)


def test_an_observation_the_protocol_does_not_give_is_refused() -> None:
    result = sample()
    del result["core"]
    with pytest.raises(envelope.ProtocolError):
        MindustryScorer().score(json.dumps(result).encode())
    with pytest.raises(ValueError):
        MindustryScorer().score(b"not json")
