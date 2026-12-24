"""The Mindustry adapter: the core's `Adapter` interface, over the bridge to the plugin.

    with MindustryAdapter.connect(port) as mindustry:
        first = mindustry.reset("Fork", 42, {})
        results = mindustry.act([b'{"type": "place", "block": "duo", "x": 149, "y": 51, '
                                 b'"rotation": 0}'])
        ended = mindustry.step(600).ended

The pack registers this class under the `bulwark.adapters` entry point as `mindustry`, as
decision 0003 sets. The adapter does not start or stop a server: whoever started the server
stops it. The adapter owns its bridge connection. `connect` opens one with a read timeout that
covers the longest step request, and `close`, or the end of a `with` block, closes it. An adapter
built on a bridge the caller opened owns that bridge too, and closes it.

One step is one game tick, 1/60 s of game time.

An observation is the bridge's observe result, the object games/mindustry/protocol.md gives, as
compact UTF-8 JSON with its members in the order the protocol lists them. The adapter checks it
against the protocol before it hands it back.

An action is a UTF-8 JSON object with a `type` member and the params of the bridge message of
that name, and no other members:

    {"type": "place", "block": "duo", "x": 149, "y": 51, "rotation": 0}
    {"type": "remove", "x": 149, "y": 51}
    {"type": "rotate", "x": 149, "y": 51, "rotation": 2}

The adapter checks each action's shape and JSON types. The plugin checks the values, such as a
block's name or a tile out of range, and the adapter passes its message on as the reason an
action was refused.

An episode ends when a step reply says the game is over, when the plugin says the map ended or
went (the `-32001` and `-32000` errors), when an observation carries another `episode` than the
reset's, or when the game's tick is lower than the adapter expects. The plugin stops a step at the
tick the game ends in, so a lost or won game ends the episode in that step, and it keeps the map
loaded after a game over until the next reset.

The plugin counts map loads, and `step`, `place`, `remove` and `rotate` carry the episode the
reset returned. The plugin refuses one sent after another map loaded, with the map-ended error,
and checks that on the game thread, in the same turn as the action or the step's first tick. So
`act` makes one bridge call for each action, with no observe before it, and a step on a new map
runs no tick. An observe compares the episode too. The tick check on a step reply stays as a
second check, since a reply's tick below the expected one also means another map.

The adapter hands out an observation without its `episode`. The count says how many maps the
server loaded before, so it would make two runs of one seed differ on a server that ran something
first.

A step that ends the episode in a game over carries the outcome and the final observation, which
the adapter reads with one more observe while the map is still loaded. The outcome is a win when
the winner is the agent's own team, None when the winner is `derelict`, which the plugin names
when no team is left, so no team won, and a loss for any other winner. A step that ends the
episode because the map ended or went carries neither, since the game said nothing of a winner
and its state is gone.
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from types import TracebackType
from typing import Any, NoReturn, Protocol, Self

from bulwark_core.adapter import (
    ActionResult,
    Capabilities,
    EpisodeEndedError,
    Outcome,
    ResetResult,
    Seeded,
    StepResult,
)
from bulwark_mindustry import client, envelope

__all__ = [
    "STEP_READ_TIMEOUT_SECONDS",
    "Bridge",
    "Command",
    "MindustryAdapter",
    "decode_action",
    "split_steps",
]

CAPABILITIES = Capabilities(can_pause=True, fixed_step=True, seeded=Seeded.YES)
"""Seeded is YES as measured: the runs measured repeat at every step, on a fresh server or after a
full game. The plugin runs the ground pathfinder on game time, turns off the place sound's
wall-clock draw, empties the entity pools, gives each building's neighbours a fixed order and clears
the physics bodies and the heals that still wait for the next tick. The bridge doc's "What a run can
rely on" lists the runs measured and what has not been measured."""

ACTION_PARAMS: dict[str, tuple[str, ...]] = {
    "place": ("block", "x", "y", "rotation"),
    "remove": ("x", "y"),
    "rotate": ("x", "y", "rotation"),
}
"""Each action type, and the params of the bridge message it sends, in the protocol's order."""

STEP_READ_TIMEOUT_SECONDS = 120.0
"""The read timeout `connect` sets on the bridge. It must cover the longest step request,
MAX_STEP_TICKS ticks: about 25 s at the slowest step the benchmark timed (40,211 ticks per second),
so 120 s holds for any speed down to about 8,300 ticks per second. The architecture doc's
"Finding and building an adapter" has the data."""

_ENDED_CODES = frozenset({client.NO_GAME, client.MAP_ENDED})

NO_WINNER = "derelict"
"""The winner the plugin names for a game over with no team left, so a game no team won."""


class Bridge(Protocol):
    """What the adapter needs from a connection to the plugin. BridgeClient fits it."""

    def call(self, method: str, params: Mapping[str, Any] | None = None) -> Any: ...

    def close(self) -> None: ...


@dataclass(frozen=True)
class Command:
    """One decoded action: the bridge message to send, and its params."""

    method: str
    params: dict[str, Any]


def _refuse(reason: str) -> ActionResult:
    return ActionResult("refused", reason)


def _no_repeats(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for name, value in pairs:
        if name in result:
            raise _Repeated(name)
        result[name] = value
    return result


class _Repeated(Exception):
    def __init__(self, name: str) -> None:
        super().__init__(name)
        self.name = name


def _no_constant(name: str) -> NoReturn:
    raise ValueError(f"{name} is not JSON")


def decode_action(data: bytes) -> Command | ActionResult:
    """Read one action. Return its command, or a refused result that says what is wrong."""
    if not isinstance(data, bytes):
        return _refuse(f"An action must be bytes, got {type(data).__name__}.")
    try:
        value = json.loads(
            data.decode("utf-8"), object_pairs_hook=_no_repeats, parse_constant=_no_constant
        )
    except _Repeated as repeated:
        return _refuse(f"The action repeats the member {repeated.name}.")
    except (ValueError, RecursionError):
        # Nesting too deep for the parser raises RecursionError, as envelope.decode_reply finds.
        return _refuse("The action is not valid UTF-8 JSON.")
    if not isinstance(value, dict):
        return _refuse(f"The action must be a JSON object, got {type(value).__name__}.")
    action_type = value.get("type")
    if not isinstance(action_type, str) or action_type not in ACTION_PARAMS:
        types = ", ".join(ACTION_PARAMS)
        return _refuse(f"The action's type must be one of {types}, got {action_type!r}.")
    names = ACTION_PARAMS[action_type]
    if set(value) != {"type", *names}:
        members = ", ".join(("type", *names))
        return _refuse(
            f"A {action_type} action has the members {members}, and no others, "
            f"got {', '.join(value)}."
        )
    params = {name: value[name] for name in names}
    for name, param in params.items():
        if name == "block":
            if not isinstance(param, str) or not param:
                return _refuse(f"The action's block must be a name, got {param!r}.")
        elif isinstance(param, bool) or not isinstance(param, int):
            return _refuse(f"The action's {name} must be an integer, got {param!r}.")
    return Command(action_type, params)


def split_steps(count: int, limit: int) -> Iterator[int]:
    """Split `count` ticks into requests of at most `limit` ticks each, in order.

    It yields one request at a time, so a huge count holds no list of them in memory. A limit
    below 1 raises ValueError, since no request could ever finish the count.
    """
    if limit < 1:
        raise ValueError(f"limit must be 1 or more, got {limit}")
    while count > 0:
        ticks = min(count, limit)
        yield ticks
        count -= ticks


def encode_observation(result: Any) -> bytes:
    """Return an observe result as the adapter hands it out: compact UTF-8 JSON, no `episode`."""
    handed_out = {name: value for name, value in result.items() if name != "episode"}
    return json.dumps(
        handed_out, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf-8")


class MindustryAdapter:
    """The core's `Adapter` for Mindustry, over one bridge connection.

    Before the first reset, and after an episode ends, there is no episode: `observe` and `act`
    raise EpisodeEndedError, and `step` reports ended, without a request to the plugin. A refused
    reset leaves no episode too, since the plugin may have unloaded the old map.

    The adapter owns `bridge` from here on, and `close` closes it. A bridge the caller opens
    needs a read timeout that covers the longest step request, MAX_STEP_TICKS ticks, as
    STEP_READ_TIMEOUT_SECONDS does. `connect` opens one with it.
    """

    @classmethod
    def connect(cls, port: int = client.DEFAULT_PORT, host: str = client.DEFAULT_HOST) -> Self:
        """Connect to the plugin on a running server, and return an adapter that owns the bridge.

        The bridge's read timeout is STEP_READ_TIMEOUT_SECONDS.
        """
        return cls(client.BridgeClient.connect(port, host, timeout=STEP_READ_TIMEOUT_SECONDS))

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    def __init__(self, bridge: Bridge) -> None:
        self._bridge = bridge
        self._tick: int | None = None
        """The tick the episode is at, as the adapter last saw it. None when there is no episode."""
        self._episode: int | None = None
        """The plugin's episode number from the reset. None when there is no episode."""
        self._team: str | None = None
        """The agent's team, from the reset's observation. A winner of this team is a win."""

    def close(self) -> None:
        """Close the bridge connection. The server keeps running."""
        self._bridge.close()

    def capabilities(self) -> Capabilities:
        return CAPABILITIES

    def reset(self, map: str, seed: int, settings: Mapping[str, Any]) -> ResetResult:
        """Start an episode on a built-in map. The settings are `mode`, survival by default,
        and `ground`, which puts the map's ground in this first observation when it is true.

        A map, seed or setting the plugin refuses raises client.RemoteError.
        """
        self._end()
        params = {"map": map, "seed": seed, "settings": dict(settings)}
        result = self._bridge.call("reset", params)
        parsed = client.parse_reset_result(result)
        self._tick = parsed.observation.tick
        self._episode = parsed.observation.episode
        self._team = parsed.observation.team
        return ResetResult(
            settings=parsed.settings, observation=encode_observation(result["observation"])
        )

    def observe(self) -> bytes:
        expected = self._episode_tick()
        result = self._call_or_end("observe")
        parsed = client.parse_observation(result)
        if parsed.episode != self._episode:
            message = (
                f"the game is in episode {parsed.episode}, not the reset's episode "
                f"{self._episode}, so another map has loaded"
            )
            self._end()
            raise EpisodeEndedError(message)
        self._check_tick(parsed.tick, expected)
        return encode_observation(result)

    def act(self, actions: Sequence[bytes]) -> list[ActionResult]:
        """Send each action in order, one bridge call each, and say what the game did with each.

        Each call carries the episode, and the plugin refuses it if another map has loaded since
        the reset. That ends the episode, and raises EpisodeEndedError, with no later action sent.
        With no episode running, it raises that error without any call. With no action to send,
        because the list is empty or no action in it can be read, it makes no call, so it does not
        notice a map change. The next observe does.
        """
        decoded = [decode_action(action) for action in actions]
        self._episode_tick()
        return [self._send(command) for command in decoded]

    def step(self, count: int) -> StepResult:
        """Run `count` ticks, split into requests the plugin takes, and say if the episode ended.

        A game over ends the episode, and the plugin runs no tick past the one the game ended in.
        The result then carries the outcome and the final observation, as the module doc says.
        """
        if isinstance(count, bool) or not isinstance(count, int) or count < 1:
            raise ValueError(f"count must be a whole number of 1 or more, got {count!r}")
        try:
            for ticks in split_steps(count, client.MAX_STEP_TICKS):
                expected = self._episode_tick() + ticks
                reply = client.parse_step_result(
                    self._call_or_end("step", {"ticks": ticks, "episode": self._episode})
                )
                if reply.game_over:
                    return self._game_over(reply)
                self._check_tick(reply.tick, expected)
        except EpisodeEndedError:
            return StepResult(ended=True)
        return StepResult(ended=False)

    def _game_over(self, reply: client.StepReply) -> StepResult:
        """End the episode on a game over, with its outcome and the final observation.

        The plugin keeps the map loaded at the tick the game ended in, so one more observe reads
        the final state. If that observe finds the map ended or changed, there is no final
        observation, and the outcome still stands. If it fails in any other way, the error is
        raised, and the episode has ended all the same.
        """
        outcome: Outcome | None
        if reply.winner == NO_WINNER:
            outcome = None
        elif reply.winner == self._team:
            outcome = Outcome.WIN
        else:
            outcome = Outcome.LOSS
        self._tick = reply.tick
        try:
            final: bytes | None = self.observe()
        except EpisodeEndedError:
            final = None
        finally:
            self._end()
        return StepResult(ended=True, observation=final, outcome=outcome)

    def _end(self) -> None:
        """Leave no episode running."""
        self._tick = None
        self._episode = None

    def _episode_tick(self) -> int:
        if self._tick is None:
            raise EpisodeEndedError("no episode is running: it ended, or none has started")
        return self._tick

    def _check_tick(self, tick: int, expected: int) -> None:
        """End the episode if the tick is lower than expected: a new map has started again near 0.

        A higher tick only means something else stepped the same map, such as another connection.
        """
        if tick < expected:
            self._end()
            raise EpisodeEndedError(
                f"the game is at tick {tick}, before the episode's tick {expected}, so another "
                "map has loaded"
            )
        self._tick = tick

    def _call_or_end(self, method: str, params: Mapping[str, Any] | None = None) -> Any:
        """Send a request. Raise EpisodeEndedError, and end the episode, if the map ended or went.

        Any other failure but a clean error reply ends the episode too, since the connection may
        be out of step with the plugin.
        """
        try:
            return self._bridge.call(method, params)
        except client.RemoteError as error:
            if error.code in _ENDED_CODES:
                self._end()
                raise EpisodeEndedError(error.message) from error
            if method == "step":
                self._end()
            raise
        except BaseException:
            self._end()
            raise

    def _send(self, command: Command | ActionResult) -> ActionResult:
        if isinstance(command, ActionResult):
            return command
        try:
            result = self._call_or_end(command.method, {**command.params, "episode": self._episode})
        except client.RemoteError as error:
            if error.code == envelope.INVALID_PARAMS:
                return _refuse(error.message)
            raise
        if command.method == "place":
            outcome: Any = client.parse_place_result(result)
        elif command.method == "remove":
            outcome = client.parse_remove_result(result)
        else:
            outcome = client.parse_rotate_result(result)
        return ActionResult("accepted") if outcome.accepted else _refuse(outcome.reason)
