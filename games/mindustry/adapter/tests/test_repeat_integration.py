"""Integration test that a seeded run repeats, on a real server.

It is marked `integration`, so a plain pytest run and the hooks leave it out. See conftest.py for
the command that runs it.

The test plays the repeat measurement's run twice on one server: Fork, the same seed, the same
places at the same ticks, then steps to tick 45,000 with an observe after each. Five waves spawn in
that time, and their ground units walk to the core along the pathfinder's flow field, which the
plugin builds on the game thread once per tick. The two runs must match at every step.
"""

from __future__ import annotations

import pytest

from bulwark_mindustry import repeat, server
from bulwark_mindustry.adapter import STEP_READ_TIMEOUT_SECONDS
from bulwark_mindustry.client import BridgeClient

from .conftest import RunningServer

pytestmark = pytest.mark.integration

SEED = 1

STEP_TICKS = 60
"""Twice the measurement's step, so the test takes half as long. It still compares each run at
750 steps."""

WAVES = 5
"""The waves that spawn within repeat.TICKS ticks on Fork: at tick 14,400, then every 7,200."""


def test_two_runs_of_one_seed_match_at_every_step_through_five_waves(
    mindustry_server: RunningServer,
) -> None:
    with BridgeClient.connect(mindustry_server.port, timeout=STEP_READ_TIMEOUT_SECONDS) as bridge:
        try:
            first, second = (
                repeat.play(bridge, repeat.MAP, SEED, repeat.ACTIONS, repeat.TICKS, STEP_TICKS)
                for _ in range(2)
            )
        finally:
            bridge.reset(server.DEFAULT_MAP, 0)
    assert repeat.first_divergence(first, second) is None, repeat.describe("runs", first, second)
    assert repeat.repeats(first, second), repeat.describe("runs", first, second)
    last = first.steps[-1].observation
    # The wave number is the next wave to spawn, so after five waves it is 6.
    assert last["wave"]["number"] == WAVES + 1, repeat.summary(first)
    enemies = [u for s in first.steps for u in s.observation["units"] if u["team"] == "crux"]
    assert enemies, "no wave unit was ever on the map"
