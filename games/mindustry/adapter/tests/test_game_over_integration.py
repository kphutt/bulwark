"""Integration tests for the game over in the step reply, on a real server.

They are marked `integration`, so a plain pytest run and the hooks leave them out. See conftest.py
for the command that runs them.

Mindustry's server would load its next map `roundExtraTime` seconds of wall-clock time after a game
over, 12 by default. The plugin turns that off, so the map stays until the next reset. Each test
ends with a reset, which leaves the launcher's map loaded.
"""

from __future__ import annotations

import json
import time
from collections.abc import Iterator, Mapping, Sequence
from typing import Any

import pytest

from bulwark_core.adapter import EpisodeEndedError, Outcome, StepResult
from bulwark_core.loop import LoopSettings, run_episode
from bulwark_mindustry import adapter, client, server
from bulwark_mindustry.adapter import STEP_READ_TIMEOUT_SECONDS, MindustryAdapter
from bulwark_mindustry.client import BridgeClient
from bulwark_mindustry.scoring import MindustryScorer

from .conftest import RunningServer
from .test_bridge_integration import console, run_script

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
"""The server's default wait before its own handler would load the next map after a game over."""

ROUND_EXTRA_TIME = "Packages.mindustry.net.Administration.Config.roundExtraTime.num()"
"""A script that reads the server's `roundExtraTime` setting, in seconds."""

GAME_OVER_LINE = "bulwark clock: game over, won by crux"
"""The line the plugin logs at a game over the wave team wins."""

NO_HANDLER_LINE = "bulwark clock: no ServerControl"
"""The start of the line the plugin logs if it finds no server game over handler to turn off."""

NEXT_MAP_LINES = ("Game over!", "Selected next map", "New game begins")
"""Lines the server's own game over handler logs. None should appear while the plugin runs."""


def game_over(winner: str) -> str:
    """A script that fires a game over with this winner, as the server's gameover command does."""
    return f"Events.fire(new EventType.GameOverEvent(Team.{winner})); 1"


def game_tick(mindustry_server: RunningServer) -> int:
    return int(float(run_script(mindustry_server, "Vars.state.tick")))


@pytest.fixture
def fresh(mindustry_server: RunningServer) -> Iterator[BridgeClient]:
    """A connection on a fresh reset of the launcher's map, reset again after the test."""
    with BridgeClient.connect(mindustry_server.port, timeout=STEP_READ_TIMEOUT_SECONDS) as bridge:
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
    reply = fresh.step(client.MAX_STEP_TICKS)
    assert reply.game_over
    assert reply.winner == "crux"
    # Time.run fires once its delay has passed, so in the 10th or 11th tick of the step.
    assert 100 + FALL_AFTER_TICKS <= reply.tick <= 100 + FALL_AFTER_TICKS + 1
    # The map is still the one the core fell on, paused at the tick the step reported.
    assert game_tick(mindustry_server) == reply.tick
    observation = fresh.observe()
    assert observation.tick == reply.tick
    assert observation.core is None
    assert not observation.wave.counting


def assert_the_map_stays(
    mindustry_server: RunningServer, bridge: BridgeClient, reply: client.StepReply, seen: int
) -> None:
    """Check the map the game ended on is still loaded, paused at the tick of `reply`, with the
    game still over, and that the server's own handler logged nothing after line `seen`."""
    assert run_script(mindustry_server, "Vars.state.isGame()") == "true"
    assert run_script(mindustry_server, "Vars.state.map.plainName()") == MAP
    assert game_tick(mindustry_server) == reply.tick
    # A map load would clear the game over, so a step that still reports it proves none ran.
    assert bridge.step(1) == reply
    assert bridge.observe().tick == reply.tick
    log = mindustry_server.log[seen:]
    assert not [line for line in log if any(text in line for text in NEXT_MAP_LINES)]


def test_the_map_stays_well_past_the_servers_wait_after_the_core_falls(
    mindustry_server: RunningServer, fresh: BridgeClient
) -> None:
    # The plugin found the server's handler to turn off when it started.
    assert not [line for line in mindustry_server.log if NO_HANDLER_LINE in line]
    # The server's wait is its default, so its own handler would load the next map in 12 s.
    assert float(run_script(mindustry_server, ROUND_EXTRA_TIME)) == ROUND_EXTRA_SECONDS
    seen = len(mindustry_server.log)
    fresh.step(100)
    run_script(mindustry_server, KILL_CORE_LATER)
    reply = fresh.step(client.MAX_STEP_TICKS)
    assert reply.game_over
    assert fresh.observe().core is None
    time.sleep(ROUND_EXTRA_SECONDS + 3)
    assert_the_map_stays(mindustry_server, fresh, reply, seen)
    assert fresh.observe().core is None
    assert any(GAME_OVER_LINE in line for line in mindustry_server.log[seen:])
    # Only the next reset loads a map.
    fresh.reset(MAP, 0)
    assert fresh.step(1) == client.StepReply(tick=1, game_over=False, winner=None)


def test_the_map_stays_after_the_consoles_gameover_command(
    mindustry_server: RunningServer, fresh: BridgeClient
) -> None:
    # A wait of 1 s, so the test is quick. The command runs the same handler as a fallen core.
    console(mindustry_server, "config roundExtraTime 1")
    try:
        assert float(run_script(mindustry_server, ROUND_EXTRA_TIME)) == 1
        seen = len(mindustry_server.log)
        fresh.step(40)
        console(mindustry_server, "gameover")
        wait_for_log(mindustry_server, GAME_OVER_LINE, seen)
        reply = fresh.step(1)
        assert reply == client.StepReply(tick=40, game_over=True, winner="crux")
        time.sleep(3)
        assert_the_map_stays(mindustry_server, fresh, reply, seen)
    finally:
        console(mindustry_server, f"config roundExtraTime {ROUND_EXTRA_SECONDS}")


def wait_for_log(mindustry_server: RunningServer, text: str, seen: int) -> None:
    """Wait until a line after line `seen` of the server's log holds `text`."""
    deadline = time.monotonic() + 30
    while not any(text in line for line in mindustry_server.log[seen:]):
        assert time.monotonic() < deadline, f"the server never logged {text!r}"
        time.sleep(0.1)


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


def test_the_adapter_reports_no_outcome_for_a_game_over_with_no_winner(
    mindustry_server: RunningServer,
) -> None:
    with BridgeClient.connect(mindustry_server.port, timeout=STEP_READ_TIMEOUT_SECONDS) as bridge:
        mindustry = MindustryAdapter(bridge)
        try:
            mindustry.reset(MAP, 0, {})
            run_script(mindustry_server, "Events.fire(new EventType.GameOverEvent(null)); 1")
            ended = mindustry.step(1)
            assert ended.ended
            assert ended.outcome is None
            assert ended.observation is not None
        finally:
            bridge.call("reset", {"map": MAP, "seed": 0})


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
    with RecordingBridge.connect(
        mindustry_server.port, timeout=STEP_READ_TIMEOUT_SECONDS
    ) as bridge:
        mindustry = MindustryAdapter(bridge)
        try:
            mindustry.reset(MAP, 0, {})
            assert mindustry.step(100) == StepResult(ended=False)
            run_script(mindustry_server, KILL_CORE_LATER)
            bridge.record.clear()
            ended = mindustry.step(client.MAX_STEP_TICKS)
            # One step request, with no error: its game over flag ended the episode. Then one
            # observe, for the final observation, at the tick the game ended in.
            [(method, result), (observed, final)] = bridge.record
            assert method == "step"
            assert result["game_over"] is True
            assert result["winner"] == "crux"
            assert observed == "observe"
            assert final["tick"] == result["tick"]
            assert final["core"] is None
            assert ended == StepResult(
                ended=True, observation=adapter.encode_observation(final), outcome=Outcome.LOSS
            )
            # The game is still at the tick the core fell in.
            assert game_tick(mindustry_server) == result["tick"]
            bridge.record.clear()
            with pytest.raises(EpisodeEndedError):
                mindustry.observe()
            assert mindustry.step(1) == StepResult(ended=True)
            assert bridge.record == []
        finally:
            bridge.call("reset", {"map": MAP, "seed": 0})


class Saboteur:
    """An agent that sends no actions, and on its first decision sets the core to fall later."""

    def __init__(self, mindustry_server: RunningServer) -> None:
        self.server = mindustry_server
        self.decisions = 0

    def decide(self, observation: bytes) -> Sequence[bytes]:
        if self.decisions == 0:
            run_script(self.server, KILL_CORE_LATER)
        self.decisions += 1
        return []


def test_the_core_loop_runs_until_the_core_falls_and_reports_the_loss(
    mindustry_server: RunningServer,
) -> None:
    with BridgeClient.connect(mindustry_server.port, timeout=STEP_READ_TIMEOUT_SECONDS) as bridge:
        mindustry = MindustryAdapter(bridge)
        try:
            episode = run_episode(
                mindustry,
                Saboteur(mindustry_server),
                scorer=MindustryScorer(),
                map=MAP,
                seed=0,
                settings={},
                loop=LoopSettings(steps_per_decision=4, max_steps=1_000),
            )
            # The core falls 10 ticks into the episode, in the third step of 4 ticks.
            assert episode.ended
            assert episode.outcome is Outcome.LOSS
            assert episode.decisions == 3
            assert episode.final_observation is not None
            final = json.loads(episode.final_observation)
            assert final["tick"] == FALL_AFTER_TICKS
            assert final["core"] is None
            # Scored on the real final observation: no wave has run, and no core is left.
            assert [(s.name, s.value) for s in episode.scores] == [
                ("waves_run", 0),
                ("core_health", 0.0),
            ]
        finally:
            bridge.call("reset", {"map": MAP, "seed": 0})
