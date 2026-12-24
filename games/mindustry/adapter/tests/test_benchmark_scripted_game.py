"""Unit tests for the benchmark's --scripted-game, with a stand-in bridge and a stand-in clock.

None of them starts a server. The clock moves only when the stand-ins move it, by amounts a float
holds exactly, so every printed number can be worked out by hand.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from types import SimpleNamespace
from typing import Any

import pytest

from bulwark_mindustry import benchmark, client, envelope, server
from bulwark_mindustry.agents import ScriptedAgent
from bulwark_mindustry.benchmark import Play, TimedCall
from bulwark_mindustry.scoring import MindustryScorer

OBSERVE_SECONDS = 0.25
PLACE_SECONDS = 0.1875
DECIDE_SECONDS = 0.125
SCORE_SECONDS = 0.25


class Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def perf_counter(self) -> float:
        return self.now


class ScriptedBridge:
    """A game on the plugin's side of the bridge, which moves the clock by a set time per call.

    It has one entry in `steps` for each step, in seconds. The last step ends the game at tick
    `ends_at`, unless `ends_at` is None. The team has copper until tick 600, so the agent places
    one conveyor in each of its first two decisions and none later.
    """

    def __init__(
        self,
        clock: Clock,
        steps: Sequence[float],
        *,
        reset: float = 1.5,
        ends_at: int | None = 1_500,
        waves: int = 9,
        winner: str = "crux",
    ) -> None:
        self.clock = clock
        self.steps = list(steps)
        self.reset = reset
        self.ends_at = ends_at
        self.waves = waves
        self.winner = winner
        self.tick = 0
        self.errors: dict[str, BaseException] = {}
        self.final_error: BaseException | None = None
        self.calls: list[tuple[str, dict[str, Any] | None]] = []
        self.closed = False

    def observation(self) -> dict[str, Any]:
        number = self.waves + 1
        return {
            "tick": self.tick,
            "team": "sharded",
            "wave": {
                "number": number,
                "countdown_ticks": 100,
                "counting": True,
                "coming": [
                    {"number": number + i, "enemies": []} for i in range(client.COMING_WAVES)
                ],
            },
            "core": {
                "block": "core-shard",
                "x": 111,
                "y": 84,
                "health": 1100.0,
                "items": {"copper": 9} if self.tick <= 600 else {},
            },
            "buildings": [],
            "units": [],
            "episode": 1,
        }

    def call(self, method: str, params: Mapping[str, Any] | None = None) -> Any:
        self.calls.append((method, None if params is None else dict(params)))
        if method in self.errors:
            raise self.errors[method]
        if method == "reset":
            assert params is not None
            self.clock.now += self.reset
            return {
                "map": params["map"],
                "seed": params["seed"],
                "settings": {"mode": "survival"},
                "observation": self.observation(),
            }
        if method == "step":
            assert params is not None
            self.clock.now += self.steps.pop(0)
            over = self.ends_at is not None and not self.steps
            self.tick += params["ticks"]
            if over:
                assert self.ends_at is not None
                self.tick = self.ends_at
                if self.final_error is not None:
                    self.errors["observe"] = self.final_error
            return {"tick": self.tick, "game_over": over, "winner": self.winner if over else None}
        if method == "observe":
            self.clock.now += OBSERVE_SECONDS
            return self.observation()
        assert method == "place"
        self.clock.now += PLACE_SECONDS
        return {"accepted": True}

    def close(self) -> None:
        # Longer than any call, so a clock read after the close would show.
        self.clock.now += 50.0
        self.closed = True


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    """The stand-in clock, moved by the agent's and the scorer's own work too."""
    stand_in = Clock()
    monkeypatch.setattr(benchmark, "time", SimpleNamespace(perf_counter=stand_in.perf_counter))

    class SlowAgent(ScriptedAgent):
        def decide(self, observation: bytes) -> Sequence[bytes]:
            stand_in.now += DECIDE_SECONDS
            return super().decide(observation)

    class SlowScorer(MindustryScorer):
        def score(self, observation: bytes) -> Sequence[int | float]:
            stand_in.now += SCORE_SECONDS
            return super().score(observation)

    monkeypatch.setattr(benchmark, "ScriptedAgent", SlowAgent)
    monkeypatch.setattr(benchmark, "MindustryScorer", SlowScorer)
    return stand_in


class Servers:
    """Stands in for the servers: the n-th one started serves the n-th bridge."""

    def __init__(
        self, monkeypatch: pytest.MonkeyPatch, clock: Clock, bridges: Sequence[ScriptedBridge]
    ) -> None:
        self.events: list[str] = []
        started = 0

        def start(map_name: str) -> tuple[int, list[str]]:
            nonlocal started
            started += 1
            clock.now += 1_000.0
            self.events.append(f"start {started} on {map_name}")
            return started, [f"log {started}"]

        def wait_for_port(process: int, log: list[str]) -> int:
            assert log == [f"log {process}"]
            return 5_000 + process

        def connect(port: int, timeout: float) -> ScriptedBridge:
            assert timeout == 120.0
            self.events.append(f"connect to {port}")
            return bridges[port - 5_001]

        def stop(process: int) -> None:
            clock.now += 1_000.0
            self.events.append(f"stop {process}")

        monkeypatch.setattr(benchmark, "_start", start)
        monkeypatch.setattr(benchmark, "_wait_for_port", wait_for_port)
        monkeypatch.setattr(benchmark, "BridgeClient", SimpleNamespace(connect=connect))
        monkeypatch.setattr(benchmark, "_stop", stop)
        monkeypatch.setattr(benchmark, "describe_machine", lambda: "CPU: stand-in")


def run_refused(capsys: pytest.CaptureFixture[str], runs: int) -> str:
    """Run the option, check that it failed and printed nothing on stdout, and return stderr."""
    assert benchmark.main(["--scripted-game", "--runs", str(runs)]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    return captured.err


# ---- the report ----


def test_the_report_gives_the_numbers_worked_out_by_hand(
    monkeypatch: pytest.MonkeyPatch, clock: Clock, capsys: pytest.CaptureFixture[str]
) -> None:
    # Each play has 3 steps, 3 observes (0.75 s), 2 places (0.375 s), 3 decisions (0.375 s) and
    # one score (0.25 s), so 1.75 s outside its steps. It ends at tick 1,500.
    #   play 1: steps 3.25 s, in all 5.00 s,  300 ticks per second, 1,500 / 3.25 = 462 step-only
    #   play 2: steps 5.75 s, in all 7.50 s,  200 ticks per second, 1,500 / 5.75 = 261 step-only
    #   play 3: steps 4.50 s, in all 6.25 s,  240 ticks per second, 1,500 / 4.50 = 333 step-only
    # In all 18.75 s: steps 13.50 (72%), observes 2.25 (12%), places 1.125 (6%), the rest 1.875
    # (10%).
    bridges = [
        ScriptedBridge(clock, [0.5, 2.0, 0.75], reset=1.5),
        ScriptedBridge(clock, [0.5, 1.5, 3.75], reset=2.5),
        ScriptedBridge(clock, [1.0, 1.0, 2.5], reset=3.5),
    ]
    Servers(monkeypatch, clock, bridges)
    assert benchmark.main(["--scripted-game", "--runs", "3"]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert captured.out.splitlines() == [
        "play 1: 1,500 ticks in 5.00 s, 300 ticks per second, reset 1.50 s, waves_run 9",
        "play 2: 1,500 ticks in 7.50 s, 200 ticks per second, reset 2.50 s, waves_run 9",
        "play 3: 1,500 ticks in 6.25 s, 240 ticks per second, reset 3.50 s, waves_run 9",
        "median of 3 plays of the scripted game on Maze, seed 0, 600 ticks per decision: "
        "240 ticks per second (range 200 to 300)",
        "median time of a play: 6.25 s (range 5.00 to 7.50)",
        "time in step: 72.0%, calls: 9",
        "time in observe: 12.0%, calls: 9",
        "time in actions: 6.0%, calls: 6",
        "time in everything else: 10.0%",
        "lowest step-only rate of a play: 261 ticks per second, in play 2 "
        "(1,500 ticks in 5.75 s over 3 steps)",
        "CPU: stand-in",
    ]


def test_the_report_writes_large_numbers_with_commas() -> None:
    # 1,001 steps of 1/16 s are 62.5625 s: 83.4% of 75 s, and 600,600 / 62.5625 = 9,600.
    calls = (TimedCall("step", 0.0625, 0.0),) * 1_001
    play = Play(ticks=600_600, seconds=75.0, reset_seconds=1.0, waves_run=9, calls=calls)
    lines = benchmark.describe_plays([play])
    assert lines[0].startswith("play 1: 600,600 ticks in 75.00 s, 8,008 ticks per second, ")
    assert lines[1].endswith(": 8,008 ticks per second (range 8,008 to 8,008)")
    assert lines[3] == "time in step: 83.4%, calls: 1,001"
    assert lines[7:] == [
        "lowest step-only rate of a play: 9,600 ticks per second, in play 1 "
        "(600,600 ticks in 62.56 s over 1,001 steps)"
    ]


# ---- how a play runs ----


def test_each_play_has_its_own_server_stopped_before_the_next_starts(
    monkeypatch: pytest.MonkeyPatch, clock: Clock
) -> None:
    bridges = [ScriptedBridge(clock, [0.5, 0.5, 0.5]) for _ in range(2)]
    servers = Servers(monkeypatch, clock, bridges)
    assert benchmark.main(["--scripted-game", "--runs", "2"]) == 0
    assert servers.events == [
        "start 1 on Maze",
        "connect to 5001",
        "stop 1",
        "start 2 on Maze",
        "connect to 5002",
        "stop 2",
    ]
    assert [bridge.closed for bridge in bridges] == [True, True]


def test_a_play_sends_the_calls_of_the_planned_game(clock: Clock) -> None:
    bridge = ScriptedBridge(clock, [0.5, 0.5, 0.5])
    play = benchmark.play_scripted_game(bridge, 1)
    assert bridge.calls[0] == ("reset", {"map": "Maze", "seed": 0, "settings": {}})
    methods = [method for method, _ in bridge.calls]
    assert methods == [
        "reset", "place", "step", "observe", "place", "step", "observe", "step", "observe",
    ]  # fmt: skip
    steps = [params for method, params in bridge.calls if method == "step"]
    assert steps == [{"ticks": 600, "episode": 1}] * 3
    assert [call.method for call in play.calls] == methods[1:]


def test_a_win_is_a_valid_play(clock: Clock) -> None:
    play = benchmark.play_scripted_game(ScriptedBridge(clock, [0.5, 0.5], winner="sharded"), 1)
    assert play.ticks == 1_500


def test_a_play_that_ends_in_its_first_step_is_valid(clock: Clock) -> None:
    play = benchmark.play_scripted_game(ScriptedBridge(clock, [0.5], ends_at=300), 1)
    assert (play.ticks, play.step_rate) == (300, 600.0)


@pytest.mark.parametrize("as_error", [False, True])
def test_a_refused_action_is_timed_and_the_play_still_counts(clock: Clock, as_error: bool) -> None:
    class Refusing(ScriptedBridge):
        def call(self, method: str, params: Mapping[str, Any] | None = None) -> Any:
            reply = super().call(method, params)
            if method != "place":
                return reply
            if as_error:
                raise client.RemoteError(
                    1, envelope.ErrorObject(envelope.INVALID_PARAMS, "Out of range.", None)
                )
            return {"accepted": False, "reason": "The tile is taken."}

    play = benchmark.play_scripted_game(Refusing(clock, [0.5, 0.5, 0.5]), 1)
    assert play.ticks == 1_500
    assert benchmark.seconds_in(play.calls, benchmark.ACTION_METHODS) == (0.375, 2)


# ---- the wrapper and the split ----


def test_the_wrapper_passes_calls_on_and_keeps_method_and_seconds(clock: Clock) -> None:
    bridge = ScriptedBridge(clock, [2.0], ends_at=None)
    timed = benchmark.TimedBridge(bridge)
    reply = timed.call("step", {"ticks": 600})
    assert reply == {"tick": 600, "game_over": False, "winner": None}
    assert bridge.calls == [("step", {"ticks": 600})]
    assert timed.calls == [TimedCall("step", 2.0, 102.0)]
    timed.close()
    assert bridge.closed


def test_the_wrapper_adds_no_parameters_to_a_call_that_has_none(clock: Clock) -> None:
    bridge = ScriptedBridge(clock, [])
    benchmark.TimedBridge(bridge).call("observe")
    assert bridge.calls == [("observe", None)]


def test_the_wrapper_keeps_a_call_that_raised_and_raises_its_error(clock: Clock) -> None:
    class Refusing(ScriptedBridge):
        def call(self, method: str, params: Mapping[str, Any] | None = None) -> Any:
            clock.now += 0.5
            raise ConnectionResetError("gone")

    timed = benchmark.TimedBridge(Refusing(clock, []))
    with pytest.raises(ConnectionResetError, match="gone"):
        timed.call("place")
    assert timed.calls == [TimedCall("place", 0.5, 100.5)]


def test_the_split_leaves_out_the_reset_and_the_calls_before_it() -> None:
    hello, reset, step, observe = (
        TimedCall(method, 1.0, 0.0) for method in ("hello", "reset", "step", "observe")
    )
    assert benchmark.split_at_reset([hello, reset, step, observe]) == (reset, (step, observe))


def test_place_remove_and_rotate_are_actions_and_an_unknown_call_is_everything_else() -> None:
    def call(method: str, seconds: float) -> TimedCall:
        return TimedCall(method, seconds, 0.0)

    calls = (
        call("place", 1.0),
        call("remove", 2.0),
        call("rotate", 4.0),
        call("other", 8.0),
        call("observe", 16.0),
        call("step", 32.0),
        call("step", 32.0),
    )
    play = Play(ticks=1_200, seconds=100.0, reset_seconds=1.0, waves_run=9, calls=calls)
    assert benchmark.describe_plays([play])[3:7] == [
        "time in step: 64.0%, calls: 2",
        "time in observe: 16.0%, calls: 1",
        "time in actions: 7.0%, calls: 3",
        "time in everything else: 13.0%",
    ]


# ---- what makes a run invalid ----


def test_a_play_that_reaches_the_cap_is_refused(
    monkeypatch: pytest.MonkeyPatch, clock: Clock, capsys: pytest.CaptureFixture[str]
) -> None:
    bridge = ScriptedBridge(clock, [0.5] * 200, ends_at=None)
    Servers(monkeypatch, clock, [bridge])
    assert run_refused(capsys, 1) == "error: play 1 reached the cap of 120,000 ticks\n"
    assert bridge.steps == []


def test_a_game_over_in_the_step_that_reaches_the_cap_is_refused(clock: Clock) -> None:
    bridge = ScriptedBridge(clock, [0.5] * 200, ends_at=119_900)
    with pytest.raises(benchmark.InvalidGameError, match="play 4 reached the cap"):
        benchmark.play_scripted_game(bridge, 4)


def test_a_game_over_in_the_step_before_the_cap_is_valid(clock: Clock) -> None:
    bridge = ScriptedBridge(clock, [0.5] * 199, ends_at=119_400)
    assert benchmark.play_scripted_game(bridge, 1).ticks == 119_400


def test_a_game_over_that_no_team_won_is_refused(
    monkeypatch: pytest.MonkeyPatch, clock: Clock, capsys: pytest.CaptureFixture[str]
) -> None:
    Servers(monkeypatch, clock, [ScriptedBridge(clock, [0.5, 0.5], winner="derelict")])
    message = "error: play 1 did not end in a game over with an outcome\n"
    assert run_refused(capsys, 1) == message


def test_a_game_over_with_no_final_observation_is_refused(
    monkeypatch: pytest.MonkeyPatch, clock: Clock, capsys: pytest.CaptureFixture[str]
) -> None:
    bridge = ScriptedBridge(clock, [0.5, 0.5])
    bridge.final_error = client.RemoteError(
        1, envelope.ErrorObject(client.NO_GAME, "No map is loaded.", None)
    )
    Servers(monkeypatch, clock, [bridge])
    assert run_refused(capsys, 1) == "error: play 1 ended with no final observation\n"


@pytest.mark.parametrize(("ends_at", "waves"), [(1_501, 9), (1_500, 8)])
def test_plays_that_end_at_another_tick_or_wave_are_refused(
    monkeypatch: pytest.MonkeyPatch,
    clock: Clock,
    capsys: pytest.CaptureFixture[str],
    ends_at: int,
    waves: int,
) -> None:
    same = [ScriptedBridge(clock, [0.5, 0.5, 0.5]) for _ in range(2)]
    other = ScriptedBridge(clock, [0.5, 0.5, 0.5], ends_at=ends_at, waves=waves)
    servers = Servers(monkeypatch, clock, [*same, other])
    assert run_refused(capsys, 4) == (
        f"error: play 3 ended at tick {ends_at:,} with waves_run {waves}, but "
        "play 1 ended at tick 1,500 with waves_run 9\n"
    )
    assert servers.events[-1] == "stop 3"


@pytest.mark.parametrize("method", ["reset", "place", "step", "observe"])
def test_a_failed_call_in_a_later_play_stops_the_run_with_no_speed(
    monkeypatch: pytest.MonkeyPatch,
    clock: Clock,
    capsys: pytest.CaptureFixture[str],
    method: str,
) -> None:
    good, bad = (ScriptedBridge(clock, [0.5, 0.5]) for _ in range(2))
    bad.errors[method] = client.ConnectionClosedError("the plugin closed the connection")
    servers = Servers(monkeypatch, clock, [good, bad])
    assert run_refused(capsys, 3) == "error: the plugin closed the connection\n"
    assert servers.events[-1] == "stop 2"
    assert bad.closed


def test_a_server_that_does_not_start_is_an_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def start(_map: str) -> None:
        raise server.LauncherError("no java")

    monkeypatch.setattr(benchmark, "_start", start)
    assert run_refused(capsys, 1) == "error: no java\n"


# ---- the command line ----


@pytest.mark.parametrize("name", ["Maze", server.DEFAULT_MAP])
def test_a_map_with_the_scripted_game_is_refused(
    capsys: pytest.CaptureFixture[str], name: str
) -> None:
    with pytest.raises(SystemExit) as stopped:
        benchmark.parse_args(["--scripted-game", "--map", name])
    assert stopped.value.code == 2
    assert capsys.readouterr().err.endswith(
        "error: --map can't be used with --scripted-game: the agent has a layout for Maze only\n"
    )


def test_the_scripted_game_has_nine_plays_by_default() -> None:
    args = benchmark.parse_args(["--scripted-game"])
    assert (args.scripted_game, args.runs, args.map) == (True, 9, "Maze")


def test_without_the_option_the_map_and_runs_are_as_before() -> None:
    args = benchmark.parse_args([])
    assert (args.scripted_game, args.runs, args.map) == (False, 9, server.DEFAULT_MAP)
    assert benchmark.parse_args(["--map", "Maze"]).map == "Maze"


def test_the_help_names_the_defaults_and_the_option(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        benchmark.parse_args(["--help"])
    text = " ".join(capsys.readouterr().out.split())
    assert f"a built-in map ({server.DEFAULT_MAP})" in text
    assert "timed steps, or plays of the game (9)" in text
    assert "time whole games of the scripted agent on Maze instead" in text


def test_without_the_option_main_prints_the_idle_steps_as_before(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    started: list[str] = []

    def start(map_name: str) -> tuple[None, list[str]]:
        started.append(map_name)
        return None, []

    monkeypatch.setattr(benchmark, "_start", start)
    monkeypatch.setattr(benchmark, "_wait_for_port", lambda _p, _l: 1)
    monkeypatch.setattr(benchmark, "_stop", lambda _p: None)
    monkeypatch.setattr(benchmark, "measure", lambda _port, _runs, **_kwargs: [3_000.0, 1_000.0])
    monkeypatch.setattr(benchmark, "describe_machine", lambda: "CPU: stand-in")
    assert benchmark.main(["--runs", "2"]) == 0
    assert started == [server.DEFAULT_MAP]
    assert capsys.readouterr().out.splitlines() == [
        "run 1: 3,000 ticks per second",
        "run 2: 1,000 ticks per second",
        f"median of 2 runs of 10,000 ticks on {server.DEFAULT_MAP}: 2,000 ticks per second",
        "CPU: stand-in",
    ]
