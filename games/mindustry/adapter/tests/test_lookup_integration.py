"""Integration test: a recorded run through the adapter the lookup finds, on a real server.

It is marked `integration`, so a plain pytest run and the hooks leave it out. See conftest.py for
the command that runs it.
"""

from __future__ import annotations

import importlib.metadata
from collections.abc import Sequence
from pathlib import Path

import pytest

from bulwark_core.events import read_events
from bulwark_core.lookup import find_adapter
from bulwark_core.loop import LoopSettings, Recording, run_episode
from bulwark_core.runs import Distribution, read_run
from bulwark_mindustry import server
from bulwark_mindustry.adapter import MindustryAdapter
from bulwark_mindustry.scoring import MindustryScorer

from .conftest import RunningServer

pytestmark = pytest.mark.integration

COMMIT = "0123456789abcdef0123456789abcdef01234567"


class Idle:
    def decide(self, observation: bytes) -> Sequence[bytes]:
        return []


def test_a_recorded_run_through_the_found_adapter_on_a_real_server(
    mindustry_server: RunningServer, tmp_path: Path
) -> None:
    found = find_adapter("mindustry")
    assert found.adapter_class is MindustryAdapter
    with MindustryAdapter.connect(mindustry_server.port) as mindustry:
        try:
            episode = run_episode(
                mindustry,
                Idle(),
                scorer=MindustryScorer(),
                map=server.DEFAULT_MAP,
                seed=5,
                settings={},
                loop=LoopSettings(steps_per_decision=600, max_steps=1200),
                record=Recording(
                    runs_dir=tmp_path / "runs",
                    found=found,
                    core=Distribution("bulwark-core", importlib.metadata.version("bulwark-core")),
                    commit=COMMIT,
                    diff=b"",
                ),
            )
        finally:
            mindustry.reset(server.DEFAULT_MAP, 0, {})
    assert episode.folder is not None
    record = read_run(episode.folder)
    assert record.game == "mindustry"
    assert record.pack == Distribution(
        "bulwark-mindustry", importlib.metadata.version("bulwark-mindustry")
    )
    assert record.map == server.DEFAULT_MAP
    log = read_events(episode.folder)
    assert log.complete
    assert episode.steps == 1200
