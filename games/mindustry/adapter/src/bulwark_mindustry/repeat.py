"""Measure whether a seeded run repeats: the same map, seed and actions, run more than once.

Run it from anywhere in the repo, with the pinned JDK on PATH, in a mise-activated shell or
through `mise exec --`:

    python -m bulwark_mindustry.repeat

Each run is a reset, then the same blocks placed at the same ticks, then steps of a fixed length
until the run's last tick, with an observe after each step. The blocks are two mechanical drills on
the copper ore by Fork's core, each feeding a duo beside it, so the duos have ammunition and fire
once the waves reach them. A run on Fork lasts long enough for several waves to spawn, walk to the
core and fight.

The script starts several servers, one after another, and does several runs on each. It compares
every run with the first run on the same server, and with the run in the same place on the first
server. For each pair it prints whether the runs repeat, and if not, the first step where the
observations differ and the fields that differ there. Each step is compared by a SHA-256 of its
observation. Type nothing: the script stops each server when its runs end.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from typing import Any

from bulwark_mindustry import benchmark, client, envelope, framing, server
from bulwark_mindustry.adapter import STEP_READ_TIMEOUT_SECONDS
from bulwark_mindustry.client import BridgeClient

MAP = "Fork"
"""A built-in map with copper ore by its core and two spawn points far from it."""

TICKS = 45_000
"""How long each run lasts. Fork's first wave runs at tick 14,400 and one more every 7,200 ticks
after it, so a run of this length sees five waves spawn. On some seeds the core falls before the
end. The plugin then stops the step at the tick the game ended in, and the run ends there, with
that step's observation as its last."""

STEP_TICKS = 30
"""The ticks in each step. A run observes after every step, so this sets how finely it compares.
A paused server waits up to one frame, 1/60 s of wall-clock time, before it serves a request, so
shorter steps make a run take longer."""

SEEDS = (1, 2, 3)
SERVERS = 2
RUNS_PER_SERVER = 2
MAX_DIFFERENCES = 12
"""How many differing fields a report lists at the first step where two runs differ."""


@dataclass(frozen=True)
class Action:
    """A block placed by `place` just before the step that starts at `tick`."""

    tick: int
    block: str
    x: int
    y: int
    rotation: int


ACTIONS = (
    # A 2 by 2 mechanical drill covers x to x + 1 and y to y + 1. Both sit wholly on copper ore,
    # and each duo touches its drill, which feeds it copper as ammunition.
    Action(0, "mechanical-drill", 141, 47, 0),
    Action(0, "duo", 143, 48, 0),
    Action(600, "mechanical-drill", 139, 49, 0),
    Action(600, "duo", 139, 51, 1),
)


@dataclass(frozen=True)
class Step:
    """One step of a run: the tick it ended at, the replies to the places sent before it, and
    the observation after it, with that observation's SHA-256."""

    tick: int
    places: tuple[Any, ...]
    observation: Any
    digest: str


@dataclass(frozen=True)
class Run:
    """A run's steps. Step 0 is the reset's observation, at tick 0. `ended` is the error that
    stopped the run early, such as another map loading, or None. `over` says how the game ended,
    when its last step ended in a game over, or is None. A game over is the end of a run, not an
    early stop: the run has every step its game had."""

    seed: int
    steps: tuple[Step, ...]
    ended: str | None
    over: str | None = None


@dataclass(frozen=True)
class Divergence:
    """The first step where two runs differ, and what differs there."""

    step: int
    tick: int
    fields: tuple[str, ...]


def without_episode(observation: Any) -> Any:
    """Return an observation without its `episode`, which counts the server's map loads.

    It differs between two runs on one server, so a comparison must leave it out.
    """
    if not isinstance(observation, dict):
        return observation
    return {name: value for name, value in observation.items() if name != "episode"}


def canonical(value: Any) -> bytes:
    """Return the bytes the plugin writes for a JSON value: members in order, no spaces, UTF-8.

    The client parses each reply into Python values, so this writes the result out again. Two
    observations give the same bytes exactly when they hold the same values in the same order.
    """
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()


def digest(value: Any) -> str:
    """Return the SHA-256 of a JSON value's canonical bytes, as lowercase hex."""
    return hashlib.sha256(canonical(value)).hexdigest()


def differences(left: Any, right: Any, path: str = "") -> Iterator[str]:
    """Yield the path of every field where two JSON values differ, in document order.

    A path names members with dots and list entries with brackets, such as `units[3].x`. Lists of
    different lengths yield the path of their length, `units.length`, then compare the entries the
    two share. An object whose members differ yields the path of the object itself.
    """
    if isinstance(left, dict) and isinstance(right, dict):
        if list(left) != list(right):
            yield path or "."
            return
        for key in left:
            yield from differences(left[key], right[key], f"{path}.{key}" if path else key)
    elif isinstance(left, list) and isinstance(right, list):
        if len(left) != len(right):
            yield f"{path}.length"
        for index, (a, b) in enumerate(zip(left, right, strict=False)):
            yield from differences(a, b, f"{path}[{index}]")
    elif type(left) is not type(right) or left != right:
        yield path or "."


def first_divergence(left: Run, right: Run, limit: int = MAX_DIFFERENCES) -> Divergence | None:
    """Return the first step where two runs differ, or None if they repeat.

    A step differs when its observations' hashes differ, or the replies to its places do. A run
    that has steps the other lacks differs at the first step only one of them has. Runs with the
    same steps differ at their last step, in the field `game_over`, if only one of them ended in a
    game over, or they name different winners.
    """
    for index, (a, b) in enumerate(zip(left.steps, right.steps, strict=False)):
        if a.digest != b.digest or a.places != b.places:
            fields = [f"places{path}" for path in differences(list(a.places), list(b.places))]
            fields += list(differences(a.observation, b.observation))
            return Divergence(step=index, tick=a.tick, fields=tuple(fields[:limit]))
    if len(left.steps) != len(right.steps):
        index = min(len(left.steps), len(right.steps))
        longer = left if len(left.steps) > len(right.steps) else right
        return Divergence(step=index, tick=longer.steps[index].tick, fields=("steps.length",))
    if left.over != right.over:
        index = len(left.steps) - 1
        return Divergence(step=index, tick=left.steps[index].tick, fields=("game_over",))
    return None


def schedule(actions: Sequence[Action], ticks: int, step_ticks: int) -> list[tuple[int, int]]:
    """Return each step of a run as (the tick it starts at, its length), up to `ticks`.

    Steps are `step_ticks` long, but a step ends early at the tick of the next action, so every
    action is sent exactly at its tick.
    """
    if ticks < 1 or step_ticks < 1:
        raise ValueError(f"ticks and step_ticks must be at least 1, got {ticks} and {step_ticks}")
    marks = sorted({a.tick for a in actions if 0 < a.tick < ticks})
    steps: list[tuple[int, int]] = []
    tick = 0
    for end in [*marks, ticks]:
        while tick < end:
            length = min(step_ticks, end - tick)
            steps.append((tick, length))
            tick += length
    return steps


def play(
    bridge: BridgeClient,
    map_name: str,
    seed: int,
    actions: Sequence[Action] = ACTIONS,
    ticks: int = TICKS,
    step_ticks: int = STEP_TICKS,
) -> Run:
    """Run one seeded run on a connected bridge, and return its steps."""
    reset = bridge.call("reset", {"map": map_name, "seed": seed})
    episode = reset["observation"]["episode"]
    observation = without_episode(reset["observation"])
    steps = [Step(0, (), observation, digest(observation))]
    for start, length in schedule(actions, ticks, step_ticks):
        # Send the step's requests together, then read their replies in order. The plugin serves
        # a waiting request in the same frame it finishes the one before, so this saves a frame
        # of the server's wait per request.
        sent = [
            bridge.send_request(
                "place",
                {"block": a.block, "x": a.x, "y": a.y, "rotation": a.rotation, "episode": episode},
            )
            for a in actions
            if a.tick == start
        ]
        sent.append(bridge.send_request("step", {"ticks": length, "episode": episode}))
        sent.append(bridge.send_request("observe"))
        replies = [bridge.read_reply() for _ in sent]
        for request_id, reply in zip(sent, replies, strict=True):
            if reply.id != request_id:
                raise envelope.ProtocolError(
                    f"expected the reply to request {request_id}, got one for {reply.id}"
                )
        errors = [reply.error for reply in replies if reply.error is not None]
        if errors:
            return Run(seed, tuple(steps), f"step at tick {start}: {errors[0].message}")
        places = tuple(reply.result for reply in replies[:-2])
        step = client.parse_step_result(replies[-2].result)
        tick = step.tick
        # A step stops at the tick the game ended in, which can be before its last tick.
        if not step.game_over and tick != start + length:
            # Something else stepped the same map, such as another connection. The plugin refuses
            # a step sent for another map, which is an error above.
            return Run(seed, tuple(steps), f"step at tick {start} ended at tick {tick}")
        observation = without_episode(replies[-1].result)
        if not isinstance(observation, dict) or observation.get("tick") != tick:
            # The observe is normally served in the same frame as the end of the step, before the
            # server's console could load another map, but check rather than trust that.
            return Run(seed, tuple(steps), f"the observe after tick {tick} was of another tick")
        steps.append(Step(tick, places, observation, digest(observation)))
        if step.game_over:
            return Run(seed, tuple(steps), None, f"game over at tick {tick}, won by {step.winner}")
    return Run(seed, tuple(steps), None)


def lookup(value: Any, path: str) -> Any:
    """Return the part of a JSON value that a path from `differences` names, or None if the value
    has no such part. `.length` names a list's length, and `.` the value itself."""
    for part in re.findall(r"[^.\[\]]+|\[\d+\]", path):
        if part.startswith("["):
            index = int(part[1:-1])
            if not isinstance(value, list) or index >= len(value):
                return None
            value = value[index]
        elif part == "length" and isinstance(value, list):
            value = len(value)
        elif isinstance(value, dict) and part in value:
            value = value[part]
        else:
            return None
    return value


def repeats(left: Run, right: Run) -> bool:
    """Whether two runs repeat: every step is the same, and neither run ended early.

    Two runs that stopped at the same step, such as on the same refused place, have the same
    steps, but they say nothing about the rest of the run, so they do not count. Two runs that end
    in the same game over at the same step do count: a game over is where a run ends.
    """
    return first_divergence(left, right) is None and left.ended is None and right.ended is None


def differ_in_a_shared_step(left: Run, right: Run) -> bool:
    """Whether two runs differ at a step both of them have.

    Runs that match at every shared step but stop at different steps, such as when one run's game
    ends sooner, have no answer rather than a difference.
    """
    divergence = first_divergence(left, right)
    return divergence is not None and divergence.fields != ("steps.length",)


def verdict(repeated: Sequence[bool], differ: bool) -> str:
    """Return the last line of the report, from whether each pair repeated and whether any pair
    had a step that differs."""
    if not repeated:
        return "no pairs to compare: give more than one run or server"
    if differ:
        return "some pairs differ"
    if all(repeated):
        return "every pair repeats"
    return "no pair differs, but some runs ended early, so this is not a full answer"


def describe(label: str, left: Run, right: Run) -> str:
    """Return the report for a pair of runs: one line if they repeat, else one more line for each
    differing field, with its value in each run."""
    divergence = first_divergence(left, right)
    if divergence is None:
        if repeats(left, right):
            over = f", to the {left.over}" if left.over else ""
            return f"{label}: repeat, {len(left.steps)} steps identical{over}"
        reasons = "; ".join(dict.fromkeys(r.ended for r in (left, right) if r.ended))
        return (
            f"{label}: {len(left.steps)} steps identical, but no answer, as the runs ended "
            f"early: {reasons}"
        )
    lines = [
        f"{label}: differ first at step {divergence.step} (tick {divergence.tick}) "
        f"of {len(left.steps)} and {len(right.steps)}"
    ]
    if divergence.fields == ("game_over",):
        lines.append(f"  game_over: {json.dumps(left.over)} against {json.dumps(right.over)}")
        return "\n".join(lines)
    if divergence.fields == ("steps.length",):
        shorter = left if len(left.steps) < len(right.steps) else right
        lines.append(
            "  every step both runs have is identical, but one run ended early: "
            f"{shorter.ended or 'no reason recorded'}"
        )
        return "\n".join(lines)
    a, b = left.steps[divergence.step], right.steps[divergence.step]
    for path in divergence.fields:
        if path.startswith("places"):
            inner = path.removeprefix("places") or "."
            here, there = lookup(list(a.places), inner), lookup(list(b.places), inner)
        else:
            here, there = lookup(a.observation, path), lookup(b.observation, path)
        lines.append(f"  {path}: {json.dumps(here)} against {json.dumps(there)}")
    return "\n".join(lines)


def summary(run: Run) -> str:
    """Return a line on what happened in a run, to show it reached waves and combat."""
    last = run.steps[-1].observation
    wave = last["wave"]["number"]
    enemies = max(
        sum(1 for u in s.observation["units"] if u["team"] != s.observation["team"])
        for s in run.steps
    )
    blocks = sorted({b["block"] for b in last["buildings"] if b["team"] == last["team"]})
    lost = next((s.tick for s in run.steps if s.observation["core"] is None), None)
    core = f", core lost by tick {lost}" if lost is not None else ""
    over = f", {run.over}" if run.over else ""
    ended = f", ended early: {run.ended}" if run.ended else ""
    return (
        f"seed {run.seed}: {len(run.steps)} steps to tick {run.steps[-1].tick}, wave {wave}, "
        f"most enemies at once {enemies}, own blocks at the end {blocks}{core}{over}{ended}"
    )


def serve_runs(map_name: str, seeds: Sequence[int], runs: int, ticks: int, step: int) -> list[Run]:
    """Start a server, do `runs` runs of each seed on it in turn, stop it and return the runs."""
    process, log = benchmark._start(map_name)
    try:
        port = benchmark._wait_for_port(process, log)
        with BridgeClient.connect(port, timeout=STEP_READ_TIMEOUT_SECONDS) as bridge:
            bridge.hello()
            return [
                play(bridge, map_name, seed, ACTIONS, ticks, step)
                for _ in range(runs)
                for seed in seeds
            ]
    finally:
        benchmark._stop(process)


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m bulwark_mindustry.repeat",
        description="Run the same map, seed and actions more than once, and compare each step.",
    )
    parser.add_argument("--map", default=MAP, help="a built-in map (%(default)s)")
    parser.add_argument(
        "--seeds", type=int, nargs="+", default=list(SEEDS), help="the seeds (%(default)s)"
    )
    parser.add_argument("--servers", type=int, default=SERVERS, help="servers (%(default)s)")
    parser.add_argument(
        "--runs", type=int, default=RUNS_PER_SERVER, help="runs per seed per server (%(default)s)"
    )
    parser.add_argument("--ticks", type=int, default=TICKS, help="ticks per run (%(default)s)")
    parser.add_argument(
        "--step-ticks", type=int, default=STEP_TICKS, help="ticks per step (%(default)s)"
    )
    args = parser.parse_args(argv)
    if args.servers < 1 or args.runs < 1 or args.ticks < 1 or args.step_ticks < 1:
        parser.error("--servers, --runs, --ticks and --step-ticks must each be at least 1")
    return args


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    by_server: list[list[Run]] = []
    for number in range(args.servers):
        print(f"server {number + 1}: starting", flush=True)
        try:
            runs = serve_runs(args.map, args.seeds, args.runs, args.ticks, args.step_ticks)
        except (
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
        for run in runs:
            print(f"server {number + 1}, {summary(run)}", flush=True)
        by_server.append(runs)

    verdicts: list[bool] = []
    differ = False
    seeds = len(args.seeds)
    for s, runs in enumerate(by_server, start=1):
        for i in range(seeds, len(runs)):
            first, run = runs[i % seeds], runs[i]
            label = f"seed {run.seed}, server {s}, run 1 against run {i // seeds + 1}"
            print(describe(label, first, run))
            verdicts.append(repeats(first, run))
            differ = differ or differ_in_a_shared_step(first, run)
    for s, runs in enumerate(by_server[1:], start=2):
        for i, run in enumerate(runs):
            label = f"seed {run.seed}, run {i // seeds + 1}, server 1 against server {s}"
            print(describe(label, by_server[0][i], run))
            verdicts.append(repeats(by_server[0][i], run))
            differ = differ or differ_in_a_shared_step(by_server[0][i], run)
    print(verdict(verdicts, differ))
    return 0


if __name__ == "__main__":
    sys.exit(main())
