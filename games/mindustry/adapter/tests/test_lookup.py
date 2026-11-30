"""Tests for how the Mindustry adapter is found, built and closed, with a stand-in bridge.

The lookup finds this pack through its installed `bulwark.adapters` entry, and a recorded run
through the adapter it finds names this pack's distribution in its run record.
"""

from __future__ import annotations

import importlib.metadata
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from bulwark_core.events import read_events
from bulwark_core.lookup import find_adapter
from bulwark_core.loop import LoopSettings, Recording, run_episode
from bulwark_core.runs import Distribution, read_run
from bulwark_mindustry import adapter, client
from bulwark_mindustry.adapter import MindustryAdapter
from bulwark_mindustry.scoring import MindustryScorer

from .test_adapter import FakeGame

COMMIT = "0123456789abcdef0123456789abcdef01234567"

SLOWEST_TIMED_TICKS_PER_SECOND = 40_211
"""The slowest of the 27 steps the benchmark timed, from the bridge doc's measured speed."""


class Idle:
    def decide(self, observation: bytes) -> Sequence[bytes]:
        return []


def test_the_lookup_finds_this_pack_and_its_distribution() -> None:
    found = find_adapter("mindustry")
    assert found.game == "mindustry"
    assert found.adapter_class is MindustryAdapter
    assert found.pack == Distribution(
        "bulwark-mindustry", importlib.metadata.version("bulwark-mindustry")
    )


def test_a_recorded_run_through_the_found_adapter_names_this_pack(tmp_path: Path) -> None:
    found = find_adapter("mindustry")
    game = FakeGame()
    with found.adapter_class(game) as mindustry:
        episode = run_episode(
            mindustry,
            Idle(),
            scorer=MindustryScorer(),
            map="Fork",
            seed=3,
            settings={},
            loop=LoopSettings(steps_per_decision=60, max_steps=120),
            record=Recording(
                runs_dir=tmp_path / "runs",
                found=found,
                core=Distribution("bulwark-core", importlib.metadata.version("bulwark-core")),
                commit=COMMIT,
                diff=b"",
            ),
        )
    assert game.closed
    assert not episode.ended
    assert game.tick == 120
    assert episode.folder is not None
    record = read_run(episode.folder)
    assert record.game == "mindustry"
    assert record.pack == Distribution(
        "bulwark-mindustry", importlib.metadata.version("bulwark-mindustry")
    )
    assert read_events(episode.folder).complete


def test_connect_opens_a_bridge_with_the_step_read_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    opened: list[tuple[int, str, float]] = []
    game = FakeGame()

    def fake_connect(port: int, host: str, timeout: float) -> Any:
        opened.append((port, host, timeout))
        return game

    monkeypatch.setattr(client.BridgeClient, "connect", fake_connect)
    mindustry = MindustryAdapter.connect(6999, "127.0.0.2")
    assert opened == [(6999, "127.0.0.2", adapter.STEP_READ_TIMEOUT_SECONDS)]
    mindustry.reset("Fork", 1, {})
    assert game.methods() == ["reset"]


def test_connect_defaults_to_the_plugins_port_and_host(monkeypatch: pytest.MonkeyPatch) -> None:
    opened: list[tuple[int, str]] = []

    def fake_connect(port: int, host: str, timeout: float) -> Any:
        opened.append((port, host))
        return FakeGame()

    monkeypatch.setattr(client.BridgeClient, "connect", fake_connect)
    MindustryAdapter.connect()
    assert opened == [(client.DEFAULT_PORT, client.DEFAULT_HOST)]


def test_a_with_block_closes_the_bridge_and_returns_the_adapter() -> None:
    game = FakeGame()
    mindustry = MindustryAdapter(game)
    with mindustry as entered:
        assert entered is mindustry
        assert not game.closed
    assert game.closed


def test_a_with_block_closes_the_bridge_on_an_error() -> None:
    game = FakeGame()
    with pytest.raises(RuntimeError), MindustryAdapter(game):
        raise RuntimeError("boom")
    assert game.closed


def test_the_step_read_timeout_covers_the_largest_step_at_the_slowest_timed_speed() -> None:
    seconds = client.MAX_STEP_TICKS / SLOWEST_TIMED_TICKS_PER_SECOND
    assert 24 < seconds < 25
    assert adapter.STEP_READ_TIMEOUT_SECONDS == 120.0
    assert 4 * seconds <= adapter.STEP_READ_TIMEOUT_SECONDS
    assert adapter.STEP_READ_TIMEOUT_SECONDS > client.DEFAULT_TIMEOUT_SECONDS
