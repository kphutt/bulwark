"""Unit tests for the Mindustry scorer. None of them starts a server."""

import json
from typing import Any

import pytest

from bulwark_core.scoring import Direction, Scorer, ScoreSpec, check_specs
from bulwark_mindustry import client, envelope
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


def test_the_scorer_lists_waves_run_then_core_health_both_higher_is_better() -> None:
    scorer: Scorer = MindustryScorer()  # mypy checks the fit
    assert tuple(scorer.scores()) == (
        ScoreSpec("waves_run", Direction.HIGHER),
        ScoreSpec("core_health", Direction.HIGHER),
    )
    assert check_specs(scorer.scores()) == SCORES


@pytest.mark.parametrize(("number", "run"), [(1, 0), (2, 1), (31, 30)])
def test_waves_run_is_the_wave_number_minus_one(number: int, run: int) -> None:
    assert MindustryScorer().score(observation(number=number))[0] == run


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
    with pytest.raises(envelope.ProtocolError, match="core"):
        MindustryScorer().score(json.dumps(result).encode())


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (b"not json", "the observation is not valid JSON"),
        (bytes([0xFF]), "the observation is not valid UTF-8"),
        (
            observation().replace(b'"health":1100.0', b'"health":NaN', 1),
            "the observation holds NaN, which is not valid JSON",
        ),
        (
            observation().replace(b'"health":1100.0', b'"health":Infinity', 1),
            "the observation holds Infinity, which is not valid JSON",
        ),
        (
            observation().replace(b'"health":1100.0', b'"health":1e400', 1),
            "the observation holds 1e400, which is too large for a float",
        ),
        (
            observation().replace(b'{"tick":240,', b'{"tick":240,"tick":240,', 1),
            "the observation repeats the member name 'tick'",
        ),
    ],
)
def test_an_observation_that_is_not_strict_json_is_refused(data: bytes, message: str) -> None:
    # json.loads alone would read each of these: NaN as a float, and a repeat as its last value.
    assert data != observation()
    with pytest.raises(envelope.ProtocolError, match=message):
        MindustryScorer().score(data)


def test_a_core_health_too_large_for_a_float_is_refused_not_an_overflow() -> None:
    data = observation().replace(b'"health":1100.0', b'"health":' + b"1" * 401, 1)
    assert data != observation()
    with pytest.raises(envelope.ProtocolError, match="too large for a float"):
        MindustryScorer().score(data)
    with pytest.raises(envelope.ProtocolError, match="too large for a float"):
        client.parse_observation(envelope.decode_json(data, "the observation"))
