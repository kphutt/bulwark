"""Integration tests that a seeded run does not depend on what the server ran before it.

They are marked `integration`, so a plain pytest run and the hooks leave them out. See conftest.py
for the command that runs them.

Two pieces of server state used to outlive a reset, and each could make two runs of one seed, with
the same actions, differ. The bridge doc's "A third finding: what the server ran before" has the
measurements.

- The place sound. `ConstructBlock.constructFinish` drew from `Mathf.rand`, for the sound's pitch,
  only when 480 ms of wall-clock time had passed since the last finished build, on any map. So a
  build that finished soon after the last run's last build drew nothing, and one that finished
  later drew once. Wave 1's units, which spawn at random offsets, then stood elsewhere.
- The entity pools. A pooled entity, such as a bullet, takes a new id each time it goes back to
  its pool, and the entities removed in a map's last tick went back in the next map's first tick.
  So a run after a fight started its ids later, and an air unit's drift, which reads its id,
  differed.

Each test runs the same thing more than once, with something else before each run, and every run
must match the first at every step.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

import pytest

from bulwark_core.adapter import Outcome
from bulwark_core.loop import Agent
from bulwark_mindustry import server
from bulwark_mindustry.adapter import MindustryAdapter
from bulwark_mindustry.agents import IdleAgent, ScriptedAgent

from .conftest import RunningServer

pytestmark = pytest.mark.integration

STEP = 600
"""Ticks per decision, as in the scripted agent's own runs."""

SEED = 0

SOUND_GAP_SECONDS = 1.0
"""Longer than the 480 ms after which a finished build drew from `Mathf.rand`."""


@dataclass(frozen=True)
class Run:
    """Each step's observation, or the final one at a game over, with the results of the actions
    sent before it."""

    steps: tuple[tuple[bytes, str], ...]
    outcome: Outcome | None


def play(port: int, map_name: str, agent: Agent, ticks: int) -> Run:
    """Reset `map_name` at SEED, then decide, act and step STEP ticks, until `ticks` have run or
    the game ends.

    It leaves the server on its default map, paused, as every integration test does.
    """
    steps: list[tuple[bytes, str]] = []
    outcome = None
    with MindustryAdapter.connect(port) as mindustry:
        try:
            observation = mindustry.reset(map_name, SEED, {}).observation
            steps.append((observation, ""))
            for _ in range(ticks // STEP):
                results = mindustry.act(list(agent.decide(observation)))
                step = mindustry.step(STEP)
                if step.ended:
                    steps.append((step.observation or b"", repr(results)))
                    outcome = step.outcome
                    break
                observation = mindustry.observe()
                steps.append((observation, repr(results)))
        finally:
            mindustry.reset(server.DEFAULT_MAP, 0, {})
    return Run(tuple(steps), outcome)


def first_difference(left: Run, right: Run) -> int | None:
    """The first step at which two runs differ, or None if they are the same."""
    for index, (a, b) in enumerate(zip(left.steps, right.steps, strict=False)):
        if a != b:
            return index
    if len(left.steps) != len(right.steps):
        return min(len(left.steps), len(right.steps))
    return None


def test_a_scripted_run_repeats_on_a_fresh_server_and_however_long_after_the_last_build(
    fresh_server: RunningServer,
) -> None:
    # The scripted agent rebuilds walls until its core falls, so a run's last build finishes near
    # its end. The first run is the server's first, so no build has finished before it. The
    # second starts at once, and its first build finishes well within 480 ms of the first run's
    # last. The third starts after a pause, well after it. A full run is about 73,200 ticks.
    port = fresh_server.port
    runs = [play(port, "Maze", ScriptedAgent(), 120_000)]
    runs.append(play(port, "Maze", ScriptedAgent(), 120_000))
    time.sleep(SOUND_GAP_SECONDS)
    runs.append(play(port, "Maze", ScriptedAgent(), 120_000))
    assert [run.outcome for run in runs] == [Outcome.LOSS] * 3
    differences = [first_difference(runs[0], run) for run in runs[1:]]
    assert differences == [None, None], f"first differing step after run 1: {differences}"


def test_an_air_run_repeats_after_a_run_that_ended_in_a_fight(fresh_server: RunningServer) -> None:
    # Debris Field's waves are flares, whose drift reads their ids, and which shoot the core. The
    # first run is the server's first, so every pool starts empty. A scripted run on Maze then
    # fills the bullet pool, and ends with bullets removed in its last tick.
    port = fresh_server.port
    ticks = 30_000
    before = play(port, "Debris Field", IdleAgent(), ticks)
    play(port, "Maze", ScriptedAgent(), 120_000)
    after = play(port, "Debris Field", IdleAgent(), ticks)
    assert any(b'"type":"flare"' in observation for observation, _ in before.steps), (
        "no flare was ever on the map"
    )
    assert first_difference(before, after) is None
