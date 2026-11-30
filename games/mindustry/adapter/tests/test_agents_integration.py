"""Integration test for the scripted agent: two recorded runs on Maze, compared on their scores.

It is marked `integration`, so a plain pytest run and the hooks leave it out. See conftest.py for
the command that runs it.
"""

from __future__ import annotations

from importlib.metadata import version
from pathlib import Path

import pytest

from bulwark_core.adapter import Outcome
from bulwark_core.code_state import capture_code_state
from bulwark_core.loop import Agent, LoopSettings, Recording, run_episode
from bulwark_core.runs import Distribution
from bulwark_core.scoring import compare_runs, read_scores
from bulwark_mindustry import server
from bulwark_mindustry.adapter import MindustryAdapter
from bulwark_mindustry.agents import IdleAgent, ScriptedAgent
from bulwark_mindustry.client import BridgeClient
from bulwark_mindustry.scoring import MindustryScorer

from .conftest import RunningServer

pytestmark = pytest.mark.integration

MAP = "Maze"
SEED = 0
LOOP = LoopSettings(steps_per_decision=600, max_steps=60_000)
TARGET_WAVES = 5
"""The scripted agent's target. A run that sends no actions loses Maze with 2 waves run."""


def record(mindustry_server: RunningServer, agent: Agent, runs_dir: Path) -> Path:
    """Run one recorded episode of Maze at seed 0 with `agent`, and return its run folder."""
    code = capture_code_state(Path(__file__).parent)
    recording = Recording(
        runs_dir=runs_dir,
        game="mindustry",
        pack=Distribution("bulwark-mindustry", version("bulwark-mindustry")),
        core=Distribution("bulwark-core", version("bulwark-core")),
        commit=code.commit,
        diff=code.diff,
        agent={"name": type(agent).__name__},
    )
    with BridgeClient.connect(mindustry_server.port, timeout=120) as bridge:
        try:
            episode = run_episode(
                MindustryAdapter(bridge),
                agent,
                scorer=MindustryScorer(),
                map=MAP,
                seed=SEED,
                settings={},
                loop=LOOP,
                record=recording,
            )
        finally:
            bridge.call("reset", {"map": server.DEFAULT_MAP, "seed": 0})
    assert episode.folder is not None
    return episode.folder


def scores(folder: Path) -> dict[str, int | float]:
    return {score.name: score.value for score in read_scores(folder).scores}


def test_the_scripted_agent_runs_more_waves_on_maze_than_an_agent_that_sends_nothing(
    mindustry_server: RunningServer, tmp_path: Path
) -> None:
    runs_dir = tmp_path / "runs"
    scripted = record(mindustry_server, ScriptedAgent(), runs_dir)
    idle = record(mindustry_server, IdleAgent(), runs_dir)

    assert scores(scripted)["waves_run"] >= TARGET_WAVES
    # The baseline, as measured on seeds 0, 1 and 2: the core falls after 2 waves.
    baseline = read_scores(idle)
    assert baseline.outcome is Outcome.LOSS
    assert scores(idle)["waves_run"] == 2

    comparison = compare_runs(scripted, idle)
    assert comparison.better == "a"
    assert comparison.a.run == scripted.name
