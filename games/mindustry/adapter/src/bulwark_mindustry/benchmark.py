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
from collections.abc import Callable, Sequence

from bulwark_mindustry import client, envelope, framing, server
from bulwark_mindustry.client import BridgeClient

TICKS = 10_000
"""The ticks in each timed step."""

RUNS = 9
"""The timed steps, by default. The result is their median."""

WARMUP_TICKS = 2_000
START_TIMEOUT_SECONDS = 180
STEP_TIMEOUT_SECONDS = 300.0
STOP_TIMEOUT_SECONDS = 30
SCRIPT_TIMEOUT_SECONDS = 30

WAVES_OFF_SCRIPT = "Vars.state.rules.waveTimer = false"
"""Stops the wave countdown, so no enemies spawn while the benchmark steps."""


class StepCutShortError(Exception):
    """A step ran fewer ticks than it asked for, so its rate would not be the server's speed."""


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


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m bulwark_mindustry.benchmark",
        description="Measure the headless server's game ticks per second of wall-clock time.",
    )
    parser.add_argument("--map", default=server.DEFAULT_MAP, help="a built-in map (%(default)s)")
    parser.add_argument("--runs", type=int, default=RUNS, help="timed steps (%(default)s)")
    args = parser.parse_args(argv)
    if args.runs < 1:
        parser.error("--runs must be at least 1")
    return args


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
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
    except (
        StepCutShortError,
        server.LauncherError,
        OSError,
        client.RemoteError,
        client.ConnectionClosedError,
        envelope.ProtocolError,
        framing.FramingError,
        framing.StreamEndedError,
    ) as error:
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
