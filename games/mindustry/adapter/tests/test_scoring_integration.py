"""Integration tests for the Mindustry scorer, on observations from a real server.

They are marked `integration`, so a plain pytest run and the hooks leave them out. See conftest.py
for the command that runs them.
"""

from __future__ import annotations

import json

import pytest

from bulwark_mindustry import server
from bulwark_mindustry.adapter import STEP_READ_TIMEOUT_SECONDS, MindustryAdapter
from bulwark_mindustry.client import BridgeClient
from bulwark_mindustry.scoring import MindustryScorer

from .conftest import RunningServer

pytestmark = pytest.mark.integration

MAP = server.DEFAULT_MAP


def test_the_scorer_reads_a_real_observation_before_and_after_a_wave(
    mindustry_server: RunningServer,
) -> None:
    scorer = MindustryScorer()
    with BridgeClient.connect(mindustry_server.port, timeout=STEP_READ_TIMEOUT_SECONDS) as bridge:
        mindustry = MindustryAdapter(bridge)
        try:
            first = mindustry.reset(MAP, 0, {}).observation
            start = json.loads(first)
            assert start["wave"]["number"] == 1
            health = start["core"]["health"]
            assert health > 0
            assert tuple(scorer.score(first)) == (0, health)
            # A step of exactly the countdown ends with the tick that runs the first wave.
            assert not mindustry.step(start["wave"]["countdown_ticks"]).ended
            after = mindustry.observe()
            assert json.loads(after)["wave"]["number"] == 2
            assert scorer.score(after)[0] == 1
        finally:
            bridge.call("reset", {"map": MAP, "seed": 0})
