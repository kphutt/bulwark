"""Integration tests for MindustryAdapter: how an episode ends, on a real server.

They are marked `integration`, so a plain pytest run and the hooks leave them out. See conftest.py
for the command that runs them. A game over ends an episode through the step reply, which
test_game_over_integration.py covers. The tests here change maps some other way: the server's
console stops the map, during a step or between two calls, and hosts the launcher's map again.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator, Mapping
from typing import Any

import pytest

from bulwark_core.adapter import ActionResult, EpisodeEndedError, StepResult
from bulwark_mindustry import client, server
from bulwark_mindustry.adapter import MindustryAdapter
from bulwark_mindustry.client import BridgeClient

from .conftest import RunningServer
from .test_bridge_integration import console, run_script, wait_for_ticks_to_run

pytestmark = pytest.mark.integration

MAP = server.DEFAULT_MAP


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
    """An adapter in an episode on the launcher's map. The read timeout covers a step of the
    bridge's largest count. A reset afterwards leaves the launcher's map, whether or not a map
    is loaded."""
    bridge = RecordingBridge.connect(mindustry_server.port, timeout=120)
    mindustry = MindustryAdapter(bridge)
    try:
        mindustry.reset(MAP, 0, {})
        yield mindustry, bridge
    finally:
        bridge.call("reset", {"map": MAP, "seed": 0})
        mindustry.close()


def wait_until(mindustry_server: RunningServer, script: str, value: str) -> None:
    deadline = time.monotonic() + 30
    while run_script(mindustry_server, script) != value:
        assert time.monotonic() < deadline, f"{script} never became {value}"
        time.sleep(0.1)


def change_maps_between_calls(mindustry_server: RunningServer, mindustry: MindustryAdapter) -> None:
    """Step 100 ticks, then stop the map and host the launcher's map again from the console.

    The new map starts paused at tick 0, and no request runs on it before the test's own.
    """
    assert mindustry.step(100) == StepResult(ended=False)
    console(mindustry_server, "stop")
    wait_until(mindustry_server, "Vars.state.isGame()", "false")
    console(mindustry_server, f"host {server.DEFAULT_MAP} {server.DEFAULT_MODE}")
    wait_until(mindustry_server, "Vars.state.isGame()", "true")
    assert int(float(run_script(mindustry_server, "Vars.state.tick"))) == 0


def test_a_step_the_map_ends_during_reports_ended(
    mindustry_server: RunningServer, episode: tuple[MindustryAdapter, RecordingBridge]
) -> None:
    mindustry, bridge = episode
    # With the wave timer off, no wave can take the core, so only the stop can end the step.
    run_script(mindustry_server, "Vars.state.rules.waveTimer = false; 1")
    assert mindustry.step(100) == StepResult(ended=False)

    def stop_once_the_step_runs() -> None:
        wait_for_ticks_to_run(mindustry_server, 100)
        console(mindustry_server, "stop")

    stopper = threading.Thread(target=stop_once_the_step_runs)
    stopper.start()
    try:
        assert mindustry.step(client.MAX_STEP_TICKS) == StepResult(ended=True)
    finally:
        stopper.join()
    assert bridge.record[-1] == ("step", client.MAP_ENDED)


def test_a_step_after_the_map_changed_reports_ended(
    mindustry_server: RunningServer, episode: tuple[MindustryAdapter, RecordingBridge]
) -> None:
    mindustry, bridge = episode
    change_maps_between_calls(mindustry_server, mindustry)
    bridge.record.clear()
    assert mindustry.step(1) == StepResult(ended=True)
    # The step ran on the new map with no error and no game over. Only its tick, back near 0,
    # showed the change.
    assert bridge.record == [("step", None)]


def test_observe_after_the_map_changed_raises(
    mindustry_server: RunningServer, episode: tuple[MindustryAdapter, RecordingBridge]
) -> None:
    mindustry, bridge = episode
    change_maps_between_calls(mindustry_server, mindustry)
    bridge.record.clear()
    with pytest.raises(EpisodeEndedError, match="another map has loaded"):
        mindustry.observe()
    assert bridge.record == [("observe", None)]
    assert mindustry.step(1) == StepResult(ended=True)


def test_act_after_the_map_changed_raises_and_sends_no_action(
    mindustry_server: RunningServer, episode: tuple[MindustryAdapter, RecordingBridge]
) -> None:
    mindustry, bridge = episode
    change_maps_between_calls(mindustry_server, mindustry)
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
