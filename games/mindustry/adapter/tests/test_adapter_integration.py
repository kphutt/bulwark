"""Integration tests for MindustryAdapter: how an episode ends, on a real server.

They are marked `integration`, so a plain pytest run and the hooks leave them out. See conftest.py
for the command that runs them. Each test lets the launcher's map's core fall, so the server's own
game over handler loads its next map, then leaves the launcher's map loaded again.

The handler waits `roundExtraTime` seconds of wall-clock time, 12 by default, before it loads the
next map. The tests set it to 1, so they wait less.
"""

from __future__ import annotations

import time
from collections.abc import Iterator, Mapping
from typing import Any

import pytest

from bulwark_core.adapter import ActionResult, EpisodeEndedError, StepResult
from bulwark_mindustry import client, server
from bulwark_mindustry.adapter import MindustryAdapter
from bulwark_mindustry.client import BridgeClient

from .conftest import RunningServer
from .test_bridge_integration import console, run_script

pytestmark = pytest.mark.integration

MAP = server.DEFAULT_MAP

KILL_CORE = "Vars.state.rules.defaultTeam.core().kill(); 1"
"""A script that destroys the agent's core. The game's next tick sees it and calls a game over."""


class RecordingBridge(BridgeClient):
    """A bridge connection that keeps each request's method and the error code it got, if any."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.record: list[tuple[str, int | None]] = []

    def call(self, method: str, params: Mapping[str, Any] | None = None) -> Any:
        try:
            result = super().call(method, params)
        except client.RemoteError as error:
            self.record.append((method, error.code))
            raise
        self.record.append((method, None))
        return result


@pytest.fixture
def episode(mindustry_server: RunningServer) -> Iterator[tuple[MindustryAdapter, RecordingBridge]]:
    """An adapter in an episode on the launcher's map, with a short wait before the next map.

    The read timeout covers a step of the bridge's largest count.
    """
    console(mindustry_server, "config roundExtraTime 1")
    bridge = RecordingBridge.connect(mindustry_server.port, timeout=120)
    mindustry = MindustryAdapter(bridge)
    try:
        mindustry.reset(MAP, 0, {})
        yield mindustry, bridge
    finally:
        # A reset cancels any next map the game over scheduled, and leaves the launcher's map.
        bridge.call("reset", {"map": MAP, "seed": 0})
        mindustry.close()
        console(mindustry_server, "config roundExtraTime 12")


def fall_and_wait_for_the_next_map(
    mindustry_server: RunningServer, mindustry: MindustryAdapter
) -> None:
    """Step 100 ticks, let the core fall, and wait for the server to load its next map.

    The new map starts paused at tick 0, so the game's tick drops below 100 once it has loaded.
    The console runs the script on the game thread between frames, so by then the load is whole.
    """
    assert mindustry.step(100) == StepResult(ended=False)
    run_script(mindustry_server, KILL_CORE)
    # One more tick lets the game see the core is gone. The episode has not ended for the adapter
    # yet: the plugin reports no game over.
    mindustry.step(1)
    deadline = time.monotonic() + 30
    while int(float(run_script(mindustry_server, "Vars.state.tick"))) >= 100:
        assert time.monotonic() < deadline, "the server never loaded its next map"
        time.sleep(0.1)


def test_a_step_the_server_changes_maps_during_reports_ended(
    mindustry_server: RunningServer, episode: tuple[MindustryAdapter, RecordingBridge]
) -> None:
    mindustry, bridge = episode
    run_script(mindustry_server, KILL_CORE)
    # The game over comes in the step's first tick, and the next map 1 s of wall-clock time later.
    # A step of the bridge's largest count runs for far longer than that.
    assert mindustry.step(client.MAX_STEP_TICKS) == StepResult(ended=True)
    assert bridge.record[-1] == ("step", client.MAP_ENDED)


def test_a_step_after_the_server_changed_maps_reports_ended(
    mindustry_server: RunningServer, episode: tuple[MindustryAdapter, RecordingBridge]
) -> None:
    mindustry, bridge = episode
    fall_and_wait_for_the_next_map(mindustry_server, mindustry)
    bridge.record.clear()
    assert mindustry.step(1) == StepResult(ended=True)
    # The step ran on the new map with no error. Only its tick, back near 0, showed the change.
    assert bridge.record == [("step", None)]


def test_observe_after_the_server_changed_maps_raises(
    mindustry_server: RunningServer, episode: tuple[MindustryAdapter, RecordingBridge]
) -> None:
    mindustry, bridge = episode
    fall_and_wait_for_the_next_map(mindustry_server, mindustry)
    bridge.record.clear()
    with pytest.raises(EpisodeEndedError, match="another map has loaded"):
        mindustry.observe()
    assert bridge.record == [("observe", None)]
    assert mindustry.step(1) == StepResult(ended=True)


def test_act_after_the_server_changed_maps_raises_and_sends_no_action(
    mindustry_server: RunningServer, episode: tuple[MindustryAdapter, RecordingBridge]
) -> None:
    mindustry, bridge = episode
    fall_and_wait_for_the_next_map(mindustry_server, mindustry)
    bridge.record.clear()
    with pytest.raises(EpisodeEndedError):
        mindustry.act([b'{"type": "remove", "x": 1, "y": 1}'])
    assert bridge.record == [("observe", None)]


def test_an_episode_observes_acts_and_steps_on_the_real_game(
    episode: tuple[MindustryAdapter, RecordingBridge],
) -> None:
    mindustry, _ = episode
    first = mindustry.reset(MAP, 3, {"mode": "survival"})
    assert first.settings == {"mode": "survival"}
    assert first.observation == mindustry.observe()
    results = mindustry.act(
        [
            b'{"type": "place", "block": "no-such-block", "x": 1, "y": 1, "rotation": 0}',
            b'{"type": "remove", "x": 0, "y": 0}',
            b"not json",
        ]
    )
    assert [result.status for result in results] == ["refused", "refused", "refused"]
    assert all(isinstance(result, ActionResult) and result.reason for result in results)
    assert mindustry.step(120) == StepResult(ended=False)
    assert b'"tick":120,' in mindustry.observe()
