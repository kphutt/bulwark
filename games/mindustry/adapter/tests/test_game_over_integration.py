"""Integration tests for the game over in the step reply, on a real server.

They are marked `integration`, so a plain pytest run and the hooks leave them out. See conftest.py
for the command that runs them.

After a game over, the server's own handler loads its next map after `roundExtraTime` seconds of
wall-clock time, 12 by default. These tests leave it at 12, so each one checks the game over well
before that map comes, and ends with a reset, which cancels it and leaves the launcher's map.
"""

from __future__ import annotations

import time
from collections.abc import Iterator, Mapping
from typing import Any

import pytest

from bulwark_core.adapter import EpisodeEndedError, StepResult
from bulwark_mindustry import client, server
from bulwark_mindustry.adapter import MindustryAdapter
from bulwark_mindustry.client import BridgeClient

from .conftest import RunningServer
from .test_bridge_integration import run_script

pytestmark = pytest.mark.integration

MAP = server.DEFAULT_MAP

FALL_AFTER_TICKS = 10
"""How many ticks into the next step the core falls."""

KILL_CORE_LATER = (
    f"Time.run({FALL_AFTER_TICKS}, function() {{ Vars.state.rules.defaultTeam.core().kill() }}); 1"
)
"""A script that destroys the agent's core 10 ticks of game time into the next step.

`Time.run` counts game time, which passes only while a step runs. The core falls inside a tick,
so `Logic.checkGameState`, at the end of that tick's update, calls the game over in the same tick.
"""

ROUND_EXTRA_SECONDS = 12
"""The server's default wait before it loads its next map after a game over."""


def game_over(winner: str) -> str:
    """A script that fires a game over with this winner, as the server's gameover command does."""
    return f"Events.fire(new EventType.GameOverEvent(Team.{winner})); 1"


def game_tick(mindustry_server: RunningServer) -> int:
    return int(float(run_script(mindustry_server, "Vars.state.tick")))


@pytest.fixture
def fresh(mindustry_server: RunningServer) -> Iterator[BridgeClient]:
    """A connection on a fresh reset of the launcher's map. A reset after the test cancels the
    next map any game over scheduled."""
    with BridgeClient.connect(mindustry_server.port, timeout=120) as bridge:
        bridge.reset(MAP, 0)
        try:
            yield bridge
        finally:
            bridge.reset(MAP, 0)


def test_a_step_with_no_game_over_says_so(fresh: BridgeClient) -> None:
    assert fresh.step(30) == client.StepReply(tick=30, game_over=False, winner=None)


def test_a_step_stops_at_the_tick_the_core_falls_in(
    mindustry_server: RunningServer, fresh: BridgeClient
) -> None:
    fresh.step(100)
    run_script(mindustry_server, KILL_CORE_LATER)
    started = time.monotonic()
    reply = fresh.step(client.MAX_STEP_TICKS)
    assert reply.game_over
    assert reply.winner == "crux"
    # Time.run fires once its delay has passed, so in the 10th or 11th tick of the step.
    assert 100 + FALL_AFTER_TICKS <= reply.tick <= 100 + FALL_AFTER_TICKS + 1
    # The map is still the one the core fell on, paused at the tick the step reported.
    assert time.monotonic() - started < ROUND_EXTRA_SECONDS
    assert game_tick(mindustry_server) == reply.tick
    observation = fresh.observe()
    assert observation.tick == reply.tick
    assert observation.core is None
    assert not observation.wave.counting


def test_a_step_on_a_game_that_is_over_runs_no_ticks(
    mindustry_server: RunningServer, fresh: BridgeClient
) -> None:
    fresh.step(50)
    run_script(mindustry_server, game_over("sharded"))
    assert fresh.step(100) == client.StepReply(tick=50, game_over=True, winner="sharded")
    assert fresh.step(1) == client.StepReply(tick=50, game_over=True, winner="sharded")


def test_the_first_game_overs_winner_is_kept(
    mindustry_server: RunningServer, fresh: BridgeClient
) -> None:
    run_script(mindustry_server, game_over("sharded"))
    run_script(mindustry_server, game_over("crux"))
    assert fresh.step(1).winner == "sharded"


def test_a_reset_clears_the_game_over(mindustry_server: RunningServer, fresh: BridgeClient) -> None:
    run_script(mindustry_server, game_over("crux"))
    assert fresh.step(1).game_over
    fresh.reset(MAP, 0)
    assert fresh.step(1) == client.StepReply(tick=1, game_over=False, winner=None)


def test_a_game_over_with_no_winner_counts_as_won_by_derelict(
    mindustry_server: RunningServer, fresh: BridgeClient
) -> None:
    run_script(mindustry_server, "Events.fire(new EventType.GameOverEvent(null)); 1")
    assert fresh.step(1).winner == "derelict"


class RecordingBridge(BridgeClient):
    """A bridge connection that keeps each request's method, and its result or error code."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.record: list[tuple[str, Any]] = []

    def call(self, method: str, params: Mapping[str, Any] | None = None) -> Any:
        try:
            result = super().call(method, params)
        except client.RemoteError as error:
            self.record.append((method, error.code))
            raise
        self.record.append((method, result))
        return result


def test_the_adapter_ends_the_episode_on_the_game_over_before_the_next_map(
    mindustry_server: RunningServer,
) -> None:
    with RecordingBridge.connect(mindustry_server.port, timeout=120) as bridge:
        mindustry = MindustryAdapter(bridge)
        try:
            mindustry.reset(MAP, 0, {})
            assert mindustry.step(100) == StepResult(ended=False)
            run_script(mindustry_server, KILL_CORE_LATER)
            started = time.monotonic()
            bridge.record.clear()
            assert mindustry.step(client.MAX_STEP_TICKS) == StepResult(ended=True)
            # One step request, with no error: its game over flag ended the episode.
            [(method, result)] = bridge.record
            assert method == "step"
            assert result["game_over"] is True
            assert result["winner"] == "crux"
            # The server has not changed maps: the game is still at the tick the core fell in.
            assert time.monotonic() - started < ROUND_EXTRA_SECONDS
            assert game_tick(mindustry_server) == result["tick"]
            bridge.record.clear()
            with pytest.raises(EpisodeEndedError):
                mindustry.observe()
            assert mindustry.step(1) == StepResult(ended=True)
            assert bridge.record == []
        finally:
            bridge.call("reset", {"map": MAP, "seed": 0})
