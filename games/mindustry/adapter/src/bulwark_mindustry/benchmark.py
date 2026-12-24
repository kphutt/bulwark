"""Measure how fast the headless server runs game ticks, in ticks per second of wall-clock time.

Run it from anywhere in the repo, with the pinned JDK on PATH, in a mise-activated shell or
through `mise exec --`:

    python -m bulwark_mindustry.benchmark

It starts the server through the launcher, steps TICKS ticks several times on a built-in map, and
prints the rate of each run, the median, and the machine's CPU and OS. A first step runs before the
timed ones, so the JVM's warm-up is not counted. Only the step itself is timed, not the start-up.
Type nothing: the benchmark stops the server when it ends.

A step stops at a game over, so after the warm-up the benchmark turns the map's wave timer off
from the server's console: no wave can take the core during the timed steps. A step that still
runs fewer ticks than it asked for is refused, since its rate would be wrong.

With an option, it times whole games instead, with their calls and waits:

    python -m bulwark_mindustry.benchmark --scripted-game

It plays the scripted agent's game on Maze at seed 0, 600 ticks per decision, through the core's
run loop. Each play has a fresh server, and none is a warm-up. The time runs from the return of
the bridge's `reset` call to the return of `run_episode`, so it holds every step, observe and
action call, their waits, the agent's and the adapter's own work, the final observation and the
score. The server's start and stop are left out, and the reset's seconds are printed on their own.
A play's ticks are the final observation's `tick`.

After the last play it prints each play, the median and the range, the share of the time in each
kind of call, the slowest full step, the lowest step-only rate and the machine. It prints an error
and no speed if a call fails, a play does not end in a game over with an outcome and a final
observation, a play reaches MAX_GAME_TICKS, or two plays differ in their ticks or `waves_run`.
"""

from __future__ import annotations

import argparse
import os
import platform
import re
import statistics
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from bulwark_core.loop import LoopSettings, run_episode
from bulwark_mindustry import client, envelope, framing, server
from bulwark_mindustry.adapter import STEP_READ_TIMEOUT_SECONDS, Bridge, MindustryAdapter
from bulwark_mindustry.agents import ScriptedAgent
from bulwark_mindustry.client import BridgeClient
from bulwark_mindustry.scoring import MindustryScorer

TICKS = 10_000
"""The ticks in each timed step."""

RUNS = 9
"""The timed steps, or the plays of a scripted game, by default. The result is their median."""

WARMUP_TICKS = 2_000
START_TIMEOUT_SECONDS = 180
STEP_TIMEOUT_SECONDS = 300.0
STOP_TIMEOUT_SECONDS = 30
SCRIPT_TIMEOUT_SECONDS = 30

WAVES_OFF_SCRIPT = "Vars.state.rules.waveTimer = false"
"""Stops the wave countdown, so no enemies spawn while the benchmark steps."""

GAME_MAP = "Maze"
"""The map of a scripted game, the only one ScriptedAgent has a layout for."""

GAME_SEED = 0
GAME_STEP_TICKS = 600
"""The ticks a scripted game asks for between two decisions."""

MAX_GAME_TICKS = 120_000
"""The cap on a scripted game. A play that asks for this many ticks is not a valid one."""

ACTION_METHODS = ("place", "remove", "rotate")
"""The bridge calls that count as actions in a scripted game's split."""


class StepCutShortError(Exception):
    """A step ran fewer ticks than it asked for, so its rate would not be the server's speed."""


class InvalidGameError(Exception):
    """A play of the scripted game does not count, so the whole run gives no speed."""


_LISTENING = re.compile(re.escape(client.LISTENING_LINE) + r"\S+:(\d+)")


def ticks_per_second(ticks: int, seconds: float) -> float:
    """Return the rate of a step that ran `ticks` ticks in `seconds` of wall-clock time."""
    if ticks < 1:
        raise ValueError(f"ticks must be at least 1, got {ticks}")
    if seconds <= 0:
        raise ValueError(f"seconds must be above 0, got {seconds}")
    return ticks / seconds


def median_rate(rates: Sequence[float]) -> float:
    """Return the median of the runs' rates."""
    if not rates:
        raise ValueError("there are no runs to take a median of")
    return statistics.median(rates)


def parse_listening_port(line: str) -> int | None:
    """Return the port in the plugin's listening line, or None if the line is another one."""
    match = _LISTENING.search(line)
    return int(match.group(1)) if match else None


def cpu_name() -> str:
    """Return the CPU's marketing name where the OS gives it, else what platform reports."""
    if sys.platform == "win32":
        import winreg

        try:
            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0"
            ) as key:
                return str(winreg.QueryValueEx(key, "ProcessorNameString")[0]).strip()
        except OSError:
            pass
    elif sys.platform == "linux":
        try:
            with open("/proc/cpuinfo", encoding="utf-8") as info:
                for line in info:
                    if line.startswith("model name"):
                        return line.split(":", 1)[1].strip()
        except OSError:
            pass
    return platform.processor() or platform.machine()


def describe_machine() -> str:
    """Return the CPU model, core count and OS of this machine."""
    cpu = cpu_name()
    return (
        f"CPU: {cpu}, {os.cpu_count()} logical cores; "
        f"OS: {platform.system()} {platform.release()} ({platform.version()}), "
        f"{platform.machine()}"
    )


def _start(map_name: str) -> tuple[subprocess.Popen[str], list[str]]:
    command = server.prepare(map_name)
    env = dict(os.environ, **{client.PORT_VARIABLE: "0"})
    process = subprocess.Popen(  # noqa: S603
        command,
        cwd=server.SERVER_DIR,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    log: list[str] = []

    def pump() -> None:
        if process.stdout is None:
            return
        for line in process.stdout:
            log.append(line)

    threading.Thread(target=pump, name="mindustry-log", daemon=True).start()
    return process, log


def _wait_for_port(process: subprocess.Popen[str], log: list[str]) -> int:
    deadline = time.monotonic() + START_TIMEOUT_SECONDS
    seen = 0
    while time.monotonic() < deadline:
        while seen < len(log):
            port = parse_listening_port(log[seen])
            seen += 1
            if port is not None:
                return port
        if process.poll() is not None:
            break
        time.sleep(0.1)
    raise server.LauncherError("the bridge did not start. Last log lines:\n" + "".join(log[-40:]))


def _stop(process: subprocess.Popen[str]) -> None:
    if process.poll() is not None:
        return
    try:
        if process.stdin is not None:
            process.stdin.write("exit\n")
            process.stdin.flush()
        process.wait(STOP_TIMEOUT_SECONDS)
    except (OSError, subprocess.TimeoutExpired):
        process.kill()
        process.wait(STOP_TIMEOUT_SECONDS)


def check_step(reply: client.StepReply, start: int, ticks: int) -> int:
    """Return the tick a step ended at, or raise StepCutShortError if it ran short.

    `start` is the tick the step started at, and `ticks` the ticks it asked for.
    """
    if reply.game_over:
        raise StepCutShortError(
            f"the game ended at tick {reply.tick:,}, won by {reply.winner}, so a step of "
            f"{ticks:,} ticks from tick {start:,} did not run in full"
        )
    if reply.tick - start != ticks:
        raise StepCutShortError(
            f"a step of {ticks:,} ticks from tick {start:,} ended at tick {reply.tick:,}"
        )
    return reply.tick


def measure_on(
    bridge: BridgeClient,
    runs: int,
    ticks: int = TICKS,
    after_warmup: Callable[[], None] | None = None,
) -> list[float]:
    """Step `ticks` ticks `runs` times on a connected bridge, and return each run's rate.

    `after_warmup` runs once, after the warm-up step and before the timed ones. A step that runs
    short of its ticks, such as at a game over, raises StepCutShortError.
    """
    bridge.observe()  # The step needs the episode of the map the server started with.
    warmup = bridge.step(WARMUP_TICKS)
    if warmup.game_over:
        raise StepCutShortError(f"the game ended at tick {warmup.tick:,}, during the warm-up")
    if after_warmup is not None:
        after_warmup()
    tick = warmup.tick
    rates: list[float] = []
    for _ in range(runs):
        start = time.perf_counter()
        reply = bridge.step(ticks)
        elapsed = time.perf_counter() - start
        tick = check_step(reply, tick, ticks)
        rates.append(ticks_per_second(ticks, elapsed))
    return rates


def measure(
    port: int,
    runs: int,
    ticks: int = TICKS,
    after_warmup: Callable[[], None] | None = None,
) -> list[float]:
    """Connect to a running bridge, and step it as measure_on does."""
    with BridgeClient.connect(port, timeout=STEP_TIMEOUT_SECONDS) as bridge:
        bridge.hello()
        return measure_on(bridge, runs, ticks, after_warmup)


def run_console_script(process: subprocess.Popen[str], log: list[str], script: str) -> None:
    """Run JavaScript in the server's console, and wait until the server logs that it ran.

    The console runs it on the game thread, between frames, so the next request sees what it did.
    """
    marker = "bulwark-benchmark-script-done"
    seen = len(log)
    if process.stdin is None:
        raise server.LauncherError("the server has no console to send a script to")
    process.stdin.write(f'js {script}; "{marker}"\n')
    process.stdin.flush()
    deadline = time.monotonic() + SCRIPT_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        if any(marker in line for line in log[seen:]):
            return
        time.sleep(0.05)
    raise server.LauncherError(
        "the server never ran the console script. Last log lines:\n" + "".join(log[-40:])
    )


@dataclass(frozen=True)
class TimedCall:
    """One bridge call: its method, its seconds, the clock when it returned, and its reply.

    The reply is None if the call raised an error.
    """

    method: str
    seconds: float
    returned_at: float
    reply: Any


class TimedBridge:
    """Passes each call on to a bridge, and keeps how long it took and what came back."""

    def __init__(self, bridge: Bridge) -> None:
        self._bridge = bridge
        self.calls: list[TimedCall] = []

    def call(self, method: str, params: Mapping[str, Any] | None = None) -> Any:
        reply: Any = None
        start = time.perf_counter()
        try:
            reply = self._bridge.call(method, params)
            return reply
        finally:
            # A call the plugin refuses takes time too, so it is kept like any other.
            end = time.perf_counter()
            self.calls.append(TimedCall(method, end - start, end, reply))

    def close(self) -> None:
        self._bridge.close()


@dataclass(frozen=True)
class Play:
    """One valid play of the scripted game. `calls` are the bridge calls after its reset."""

    ticks: int
    seconds: float
    reset_seconds: float
    waves_run: int | float
    calls: tuple[TimedCall, ...]

    @property
    def rate(self) -> float:
        """The play's ticks per second, with its calls and waits counted."""
        return ticks_per_second(self.ticks, self.seconds)

    @property
    def step_rate(self) -> float:
        """The play's ticks per second of the time in `step` calls alone."""
        return ticks_per_second(self.ticks, seconds_in(self.calls, ("step",))[0])


def seconds_in(calls: Sequence[TimedCall], methods: Sequence[str]) -> tuple[float, int]:
    """Return the seconds spent in the calls of these methods, and how many calls there were."""
    seconds = [call.seconds for call in calls if call.method in methods]
    return sum(seconds), len(seconds)


def split_at_reset(calls: Sequence[TimedCall]) -> tuple[TimedCall, tuple[TimedCall, ...]]:
    """Return the reset call, and the calls after it. The calls before it are left out."""
    at = [call.method for call in calls].index("reset")
    return calls[at], tuple(calls[at + 1 :])


def play_scripted_game(bridge: Bridge, number: int) -> Play:
    """Play the scripted game once on a connected bridge, close the bridge, and return the play.

    `number` names the play in an error. Raises InvalidGameError if the play does not count.
    """
    timed = TimedBridge(bridge)
    with MindustryAdapter(timed) as adapter:
        episode = run_episode(
            adapter,
            ScriptedAgent(),
            scorer=MindustryScorer(),
            map=GAME_MAP,
            seed=GAME_SEED,
            settings={},
            loop=LoopSettings(steps_per_decision=GAME_STEP_TICKS, max_steps=MAX_GAME_TICKS),
        )
        stopped_at = time.perf_counter()
    if episode.steps >= MAX_GAME_TICKS:
        raise InvalidGameError(f"play {number} reached the cap of {MAX_GAME_TICKS:,} ticks")
    if episode.outcome is None:
        raise InvalidGameError(f"play {number} did not end in a game over with an outcome")
    if episode.final_observation is None:
        raise InvalidGameError(f"play {number} ended with no final observation")
    if episode.decisions < 2:
        raise InvalidGameError(f"play {number} ended in its first step, so it has no full step")
    final = client.parse_observation(
        envelope.decode_json(episode.final_observation, "the final observation"),
        with_episode=False,
    )
    reset, calls = split_at_reset(timed.calls)
    return Play(
        ticks=final.tick,
        seconds=stopped_at - reset.returned_at,
        reset_seconds=reset.seconds,
        waves_run={score.name: score.value for score in episode.scores}["waves_run"],
        calls=calls,
    )


def check_same_game(first: Play, play: Play, number: int) -> None:
    """Raise InvalidGameError if play `number` ended at another tick or wave than play 1."""
    if play.ticks != first.ticks or play.waves_run != first.waves_run:
        raise InvalidGameError(
            f"play {number} ended at tick {play.ticks:,} with waves_run {play.waves_run}, but "
            f"play 1 ended at tick {first.ticks:,} with waves_run {first.waves_run}"
        )


def play_scripted_games(runs: int) -> list[Play]:
    """Play the scripted game `runs` times, each on a fresh server, and return the plays."""
    plays: list[Play] = []
    for number in range(1, runs + 1):
        process, log = _start(GAME_MAP)
        try:
            port = _wait_for_port(process, log)
            play = play_scripted_game(
                BridgeClient.connect(port, timeout=STEP_READ_TIMEOUT_SECONDS), number
            )
        finally:
            _stop(process)
        plays.append(play)
        check_same_game(plays[0], play, number)
    return plays


def slowest_step(plays: Sequence[Play]) -> tuple[float, int, int]:
    """Return the slowest full step's ticks per second, its play's number and its end tick.

    The last step of each play is left out: the game ended in it, so it can be a few ticks and
    one wait.
    """
    steps = [
        (
            ticks_per_second(GAME_STEP_TICKS, call.seconds),
            number,
            client.parse_step_result(call.reply).tick,
        )
        for number, play in enumerate(plays, start=1)
        for call in [call for call in play.calls if call.method == "step"][:-1]
    ]
    return min(steps)


def describe_plays(plays: Sequence[Play]) -> list[str]:
    """Return the report on the plays, line by line."""
    lines = [
        f"play {number}: {play.ticks:,} ticks in {play.seconds:.2f} s, "
        f"{play.rate:,.0f} ticks per second, reset {play.reset_seconds:.2f} s, "
        f"waves_run {play.waves_run}"
        for number, play in enumerate(plays, start=1)
    ]
    rates = [play.rate for play in plays]
    seconds = [play.seconds for play in plays]
    lines.append(
        f"median of {len(plays)} plays of the scripted game on {GAME_MAP}, seed {GAME_SEED}, "
        f"{GAME_STEP_TICKS} ticks per decision: {median_rate(rates):,.0f} ticks per second "
        f"(range {min(rates):,.0f} to {max(rates):,.0f})"
    )
    lines.append(
        f"median time of a play: {statistics.median(seconds):.2f} s "
        f"(range {min(seconds):.2f} to {max(seconds):.2f})"
    )
    total = sum(seconds)
    calls = [call for play in plays for call in play.calls]
    rest = total
    for name, methods in (
        ("step", ("step",)),
        ("observe", ("observe",)),
        ("actions", ACTION_METHODS),
    ):
        spent, count = seconds_in(calls, methods)
        rest -= spent
        lines.append(f"time in {name}: {spent / total:.1%}, calls: {count:,}")
    lines.append(f"time in everything else: {rest / total:.1%}")
    rate, number, tick = slowest_step(plays)
    lines.append(
        f"slowest full {GAME_STEP_TICKS}-tick step: {rate:,.0f} ticks per second, "
        f"in play {number}, ending at tick {tick:,}"
    )
    rate, number = min((play.step_rate, number) for number, play in enumerate(plays, start=1))
    lines.append(f"lowest step-only rate of a play: {rate:,.0f} ticks per second, in play {number}")
    return lines


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m bulwark_mindustry.benchmark",
        description="Measure the headless server's game ticks per second of wall-clock time.",
    )
    # No default here, so a --map given with --scripted-game shows, whatever map it names.
    parser.add_argument("--map", help=f"a built-in map ({server.DEFAULT_MAP})")
    parser.add_argument(
        "--runs", type=int, default=RUNS, help="timed steps, or plays of the game (%(default)s)"
    )
    parser.add_argument(
        "--scripted-game",
        action="store_true",
        help=f"time whole games of the scripted agent on {GAME_MAP} instead",
    )
    args = parser.parse_args(argv)
    if args.scripted_game and args.map is not None:
        parser.error(
            f"--map can't be used with --scripted-game: the agent has a layout for {GAME_MAP} only"
        )
    if args.map is None:
        args.map = GAME_MAP if args.scripted_game else server.DEFAULT_MAP
    if args.runs < 1:
        parser.error("--runs must be at least 1")
    return args


_FAILURES = (
    StepCutShortError,
    InvalidGameError,
    server.LauncherError,
    OSError,
    client.RemoteError,
    client.ConnectionClosedError,
    envelope.ProtocolError,
    framing.FramingError,
    framing.StreamEndedError,
)
"""What stops a measurement with an error message and no speed."""


def time_scripted_game(runs: int) -> int:
    """Play the scripted game `runs` times, print the report, and return the exit code."""
    try:
        plays = play_scripted_games(runs)
    except _FAILURES as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    for line in describe_plays(plays):
        print(line)
    print(describe_machine())
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    if args.scripted_game:
        return time_scripted_game(args.runs)
    try:
        process, log = _start(args.map)
    except server.LauncherError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    try:
        rates = measure(
            _wait_for_port(process, log),
            args.runs,
            after_warmup=lambda: run_console_script(process, log, WAVES_OFF_SCRIPT),
        )
    except _FAILURES as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    finally:
        _stop(process)

    for number, rate in enumerate(rates, start=1):
        print(f"run {number}: {rate:,.0f} ticks per second")
    print(
        f"median of {len(rates)} runs of {TICKS:,} ticks on {args.map}: "
        f"{median_rate(rates):,.0f} ticks per second"
    )
    print(describe_machine())
    return 0


if __name__ == "__main__":
    sys.exit(main())
