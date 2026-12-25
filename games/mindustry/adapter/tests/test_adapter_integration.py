"""Integration tests for MindustryAdapter: how an episode ends, on a real server.

They are marked `integration`, so a plain pytest run and the hooks leave them out. See conftest.py
for the command that runs them. A game over ends an episode through the step reply, which
test_game_over_integration.py covers. The tests here change maps some other way: the server's
console stops the map, during a step or between two calls, and hosts the launcher's map again.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Iterator, Mapping
from typing import Any

import pytest

from bulwark_core.adapter import ActionResult, EpisodeEndedError, StepResult
from bulwark_mindustry import client, server
from bulwark_mindustry.adapter import STEP_READ_TIMEOUT_SECONDS, MindustryAdapter
from bulwark_mindustry.client import BridgeClient

from .conftest import RunningServer
from .test_bridge_integration import console, run_script, wait_for_a_step, wait_for_ticks_to_run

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
    bridge = RecordingBridge.connect(mindustry_server.port, timeout=STEP_READ_TIMEOUT_SECONDS)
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
    # The plugin refused the step for the old episode.
    assert bridge.record == [("step", client.MAP_ENDED)]


def test_a_step_after_another_connection_loaded_a_map_past_the_tick_runs_no_tick(
    mindustry_server: RunningServer, episode: tuple[MindustryAdapter, RecordingBridge]
) -> None:
    mindustry, bridge = episode
    assert mindustry.step(50) == StepResult(ended=False)
    with BridgeClient.connect(mindustry_server.port, timeout=STEP_READ_TIMEOUT_SECONDS) as other:
        other.reset(MAP, 1)
        # The new map is past the tick the adapter's episode is at, so no tick check can tell.
        new_tick = other.step(200).tick
        assert new_tick > 50
        bridge.record.clear()
        assert mindustry.step(30) == StepResult(ended=True)
        # One call, refused for the old episode, and the new map did not move.
        assert bridge.record == [("step", client.MAP_ENDED)]
        assert other.observe().tick == new_tick
    assert mindustry.step(1) == StepResult(ended=True)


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
    with pytest.raises(EpisodeEndedError, match="map changed"):
        mindustry.act([b'{"type": "remove", "x": 1, "y": 1}'])
    # One call, and the plugin refused it for the old episode, so nothing ran on the new map.
    assert bridge.record == [("remove", client.MAP_ENDED)]
    assert mindustry.step(1) == StepResult(ended=True)


@pytest.mark.parametrize(
    "action",
    [
        b'{"type": "place", "block": "duo", "x": 1, "y": 1, "rotation": 0}',
        b'{"type": "remove", "x": 1, "y": 1}',
        b'{"type": "rotate", "x": 1, "y": 1, "rotation": 1}',
    ],
    ids=["place", "remove", "rotate"],
)
def test_each_action_sent_after_another_connection_reset_the_map_is_refused(
    mindustry_server: RunningServer,
    episode: tuple[MindustryAdapter, RecordingBridge],
    action: bytes,
) -> None:
    mindustry, bridge = episode
    with BridgeClient.connect(mindustry_server.port, timeout=STEP_READ_TIMEOUT_SECONDS) as other:
        other.reset(MAP, 1)
    bridge.record.clear()
    with pytest.raises(EpisodeEndedError, match="map changed"):
        mindustry.act([action])
    assert bridge.record == [(json.loads(action)["type"], client.MAP_ENDED)]


def test_a_step_keeps_the_episode_and_a_reset_adds_one(
    mindustry_server: RunningServer, episode: tuple[MindustryAdapter, RecordingBridge]
) -> None:
    mindustry, bridge = episode
    first = bridge.observe().episode
    assert first is not None
    assert mindustry.step(5) == StepResult(ended=False)
    assert bridge.observe().episode == first
    with BridgeClient.connect(mindustry_server.port, timeout=STEP_READ_TIMEOUT_SECONDS) as other:
        assert other.reset(MAP, 2).observation.episode == first + 1


def test_a_refused_action_changes_nothing_on_the_new_map(
    mindustry_server: RunningServer, episode: tuple[MindustryAdapter, RecordingBridge]
) -> None:
    _, bridge = episode
    stale = bridge.observe().episode
    assert stale is not None
    with BridgeClient.connect(mindustry_server.port, timeout=STEP_READ_TIMEOUT_SECONDS) as other:
        other.reset(MAP, 1)
        before = other.observe()
        with pytest.raises(client.RemoteError) as caught:
            other.place("duo", 1, 1, 0, stale)
        assert caught.value.code == client.MAP_ENDED
        assert other.observe() == before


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


def test_a_server_numbers_its_first_map_episode_one(fresh_server: RunningServer) -> None:
    with BridgeClient.connect(fresh_server.port, timeout=STEP_READ_TIMEOUT_SECONDS) as bridge:
        wait_for_a_step(bridge)
        assert bridge.observe().episode == 1
        assert bridge.reset(MAP, 0).observation.episode == 2
