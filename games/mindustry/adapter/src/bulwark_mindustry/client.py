"""A client for the bridge socket that the bulwark plugin serves on the loopback address.

    with BridgeClient.connect(port) as client:
        hello = client.hello()

The client frames and checks messages as games/mindustry/protocol.md sets them. It may send
several requests before it reads their replies, and the replies come back in request order.
"""

from __future__ import annotations

import base64
import socket
from collections.abc import Mapping
from dataclasses import dataclass
from types import TracebackType
from typing import Any, Self

from bulwark_mindustry import envelope, framing

DEFAULT_HOST = "127.0.0.1"
"""The plugin listens on the IPv4 loopback address only."""

DEFAULT_PORT = 6870
"""The plugin's port when BULWARK_BRIDGE_PORT is not set. BulwarkPlugin.DEFAULT_PORT must match."""

PORT_VARIABLE = "BULWARK_BRIDGE_PORT"
"""The environment variable that sets the plugin's port. 0 lets the OS pick a free one."""

LISTENING_LINE = "bulwark bridge listening on "
"""The start of the line the plugin logs once it listens. BulwarkPlugin.LISTENING_LINE matches."""

MAX_STEP_TICKS = 1_000_000
"""The most ticks one step may run. Clock.MAX_STEP_TICKS must match."""

NO_GAME = -32000
"""The error code for a step or observe sent with no map loaded. Clock.NO_GAME must match."""

MAP_ENDED = -32001
"""The error code for a step whose map ended before its ticks ran, and for a step, place, remove
or rotate sent for another episode than the loaded map's. Clock.MAP_ENDED must match."""

COMING_WAVES = 10
"""How many waves an observation's coming list holds. Observation.COMING_WAVES must match."""

MAX_SEED = 2**53 - 1
"""The largest seed, as decision 0004 sets it. Reset.MAX_SEED matches."""

MODES = ("survival", "attack", "sandbox")
"""The game modes a reset takes in its settings. Reset.MODES must match, in the same order."""

DEFAULT_MODE = "survival"
"""The mode a reset uses when its settings name none. Reset.DEFAULT_MODE must match."""

MAX_COORDINATE = 32_767
"""The largest tile coordinate place takes. Construction.MAX_COORDINATE must match."""

DEFAULT_TIMEOUT_SECONDS = 10.0
_RECV_CHUNK_BYTES = 1 << 20


class ConnectionClosedError(Exception):
    """The plugin closed the connection where a reply should have been."""


class RemoteError(Exception):
    """The plugin answered a request with an error reply."""

    def __init__(self, request_id: int | None, error: envelope.ErrorObject) -> None:
        super().__init__(f"{error.message} (code {error.code})")
        self.request_id = request_id
        self.code = error.code
        self.message = error.message
        self.data = error.data


@dataclass(frozen=True)
class Hello:
    """The hello reply: the protocol version the plugin speaks, and the Mindustry version."""

    protocol_version: int
    mindustry_version: str


@dataclass(frozen=True)
class StepReply:
    """The step reply: the game's tick, and whether the game is over and which team won.

    `winner` is a team's name when `game_over` is true, and None when it is false.
    """

    tick: int
    game_over: bool
    winner: str | None


@dataclass(frozen=True)
class Enemy:
    """How many units of one type, on one team, a coming wave spawns across the whole map."""

    type: str
    team: str
    count: int


@dataclass(frozen=True)
class ComingWave:
    """One coming wave: its number, and the units it spawns, sorted by type and then team."""

    number: int
    enemies: tuple[Enemy, ...]


@dataclass(frozen=True)
class Wave:
    """The wave timer, and the waves to come.

    The first coming wave is the one the countdown runs to, and its number is `number`.
    """

    number: int
    countdown_ticks: int
    counting: bool
    coming: tuple[ComingWave, ...]


@dataclass(frozen=True)
class Core:
    """The observing team's core: its block, its tile, its health and the team's items."""

    block: str
    x: int
    y: int
    health: float
    items: dict[str, int]


@dataclass(frozen=True)
class Building:
    """One building: its block, its tile, its rotation, its health and its team."""

    block: str
    x: int
    y: int
    rotation: int
    health: float
    team: str


@dataclass(frozen=True)
class Unit:
    """One unit: its type, its position in tiles, its health and its team.

    The position has a fraction. A unit at a whole x and y stands on the center of that tile.
    """

    type: str
    x: float
    y: float
    health: float
    team: str


@dataclass(frozen=True)
class Ground:
    """What a map's ground is like when it loads: where a conveyor would go, and where ore lies.

    It does not say where enemies come from, how big the core is, or what changes later.

    Tiles are row by row from the bottom, as the protocol's tile coordinates are, so x counts from
    the left and y from the bottom. Each byte of `tiles` holds the open flag in its low bit and,
    above it, 0 for no item or an index plus one into `items`. A tile outside the map is not open.
    """

    width: int
    height: int
    items: tuple[str, ...]
    tiles: bytes

    def is_open(self, x: int, y: int) -> bool:
        """Whether the game would take a conveyor on this tile when the map loaded."""
        return self._in(x, y) and bool(self.tiles[y * self.width + x] & 1)

    def item_at(self, x: int, y: int) -> str | None:
        """The item this tile yields to a drill that can mine it (an ore, else the floor's), or
        None. A drill covers several tiles, and which of their items it mines is the game's rule."""
        if not self._in(x, y):
            return None
        index = self.tiles[y * self.width + x] >> 1
        return self.items[index - 1] if index else None

    def _in(self, x: int, y: int) -> bool:
        return 0 <= x < self.width and 0 <= y < self.height


@dataclass(frozen=True)
class Observation:
    """The observe reply. Positions are in tiles, and times are in ticks of 1/60 s.

    `episode` counts the server's map loads, as the protocol's Episode section says. It is None
    in an observation the adapter handed out, which leaves it out so that a run's bytes do not
    depend on how many maps the server loaded before.
    """

    tick: int
    team: str
    wave: Wave
    core: Core | None
    buildings: tuple[Building, ...]
    units: tuple[Unit, ...]
    episode: int | None
    ground: Ground | None = None
    """The map's ground, in the first observation of a reset that asked for it, else None."""


@dataclass(frozen=True)
class ResetResult:
    """The reset reply: the map, seed and settings the run started with, and its first observation.

    The settings have every default filled in, so they can go into a run record as they are.
    """

    map: str
    seed: int
    settings: dict[str, Any]
    observation: Observation


@dataclass(frozen=True)
class PlaceResult:
    """The place reply: whether the game took the plan, and the reason when it did not."""

    accepted: bool
    reason: str | None


@dataclass(frozen=True)
class RemoveResult:
    """The remove reply: whether the game took the deconstruct plan, and the reason when not."""

    accepted: bool
    reason: str | None


@dataclass(frozen=True)
class RotateResult:
    """The rotate reply: whether the block was turned, and the reason when it was not."""

    accepted: bool
    reason: str | None


class BridgeClient:
    """One connection to the plugin. Ids count up from 0 and are never reused on it."""

    def __init__(self, sock: socket.socket) -> None:
        self._sock = sock
        self._next_id = 0
        self.episode: int | None = None
        """The episode of the last observation this client read, from `reset` or `observe`. A step,
        place, remove or rotate that is not given an episode sends this one."""

    @classmethod
    def connect(
        cls,
        port: int = DEFAULT_PORT,
        host: str = DEFAULT_HOST,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> Self:
        """Connect to the plugin. The timeout covers the connect and every later read."""
        sock = socket.create_connection((host, port), timeout=timeout)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        return cls(sock)

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        self._sock.close()

    def send_request(self, method: str, params: Mapping[str, Any] | None = None) -> int:
        """Send a request without waiting for its reply, and return the id it was sent with."""
        request_id = self._next_id
        body = envelope.encode_request(request_id, method, params)
        self._next_id += 1
        self.send_body(body)
        return request_id

    def send_body(self, body: bytes) -> None:
        """Frame a body as it is and send it. Tests use it to send bodies that break the rules."""
        self._sock.sendall(framing.encode_frame(body))

    def send_raw(self, data: bytes) -> None:
        """Send bytes with no framing at all. Tests use it to send a bad prefix."""
        self._sock.sendall(data)

    def read_reply(self) -> envelope.Reply:
        """Wait for the next reply, and check it against the envelope."""
        body = framing.read_frame(self._read_exactly)
        if body is None:
            raise ConnectionClosedError("the plugin closed the connection")
        return envelope.decode_reply(body)

    def call(self, method: str, params: Mapping[str, Any] | None = None) -> Any:
        """Send a request, wait for its reply and return its result.

        Use it only when no earlier request is still waiting for its reply. An error reply raises
        RemoteError.
        """
        request_id = self.send_request(method, params)
        reply = self.read_reply()
        if reply.id != request_id:
            raise envelope.ProtocolError(
                f"expected the reply to request {request_id}, got one for {reply.id}"
            )
        if reply.error is not None:
            raise RemoteError(reply.id, reply.error)
        return reply.result

    def hello(self) -> Hello:
        """Ask the plugin for its protocol version and its Mindustry version.

        Raises ProtocolError if the plugin speaks another protocol version than the adapter, so
        no caller can forget to check.
        """
        result = self.call("hello")
        if not isinstance(result, dict):
            raise envelope.ProtocolError(f"the hello result must be an object, got {result!r}")
        protocol_version = result.get("protocol_version")
        mindustry_version = result.get("mindustry_version")
        if isinstance(protocol_version, bool) or not isinstance(protocol_version, int):
            raise envelope.ProtocolError("the hello result's protocol_version must be an integer")
        if not isinstance(mindustry_version, str):
            raise envelope.ProtocolError("the hello result's mindustry_version must be a string")
        if protocol_version != envelope.PROTOCOL_VERSION:
            raise envelope.ProtocolError(
                f"the plugin speaks protocol version {protocol_version}, "
                f"but the adapter speaks version {envelope.PROTOCOL_VERSION}"
            )
        return Hello(protocol_version=protocol_version, mindustry_version=mindustry_version)

    def step(self, ticks: int, episode: int | None = None) -> StepReply:
        """Run `ticks` game ticks, each 1/60 s of game time, and return the game's tick.

        The game is paused before and after. The tick is the map's game time, in whole ticks. The
        step stops early at the tick the game ends in, and runs no tick on a game that is already
        over: the reply's game_over says so. The plugin refuses a count below 1 or above
        MAX_STEP_TICKS, which raises RemoteError. A long step can take longer than the read
        timeout passed to connect.

        The plugin refuses a step for another episode than the loaded map's, and runs no tick,
        which raises RemoteError with MAP_ENDED. `episode` defaults to the last one this client
        read.
        """
        params = {"ticks": ticks, "episode": self._episode_param(episode)}
        return parse_step_result(self.call("step", params))

    def observe(self) -> Observation:
        """Read the game's state: the wave timer and the coming waves, the core and its items,
        every building and every unit.

        It runs no ticks. With no map loaded, the plugin refuses it with NO_GAME, which raises
        RemoteError.
        """
        observation = parse_observation(self.call("observe"))
        self.episode = observation.episode
        return observation

    def reset(
        self, map_name: str, seed: int, settings: Mapping[str, Any] | None = None
    ) -> ResetResult:
        """Load a map by name, seed the game's random sources, and return the first observation.

        The game starts paused at tick 0. The plugin refuses a map the server does not have, a
        seed outside 0 to MAX_SEED, and any setting but `mode`, which raises RemoteError.
        """
        params: dict[str, Any] = {"map": map_name, "seed": seed}
        if settings is not None:
            params["settings"] = dict(settings)
        result = parse_reset_result(self.call("reset", params))
        self.episode = result.observation.episode
        return result

    def _episode_param(self, episode: int | None) -> int:
        if episode is not None:
            return episode
        if self.episode is None:
            raise ValueError("this client has read no observation, so give an episode")
        return self.episode

    def place(
        self, block: str, x: int, y: int, rotation: int, episode: int | None = None
    ) -> PlaceResult:
        """Ask the game to build `block` at tile (x, y), facing `rotation`, under its normal rules.

        It runs no ticks. An accepted plan is only queued: the team's builder builds it during
        later steps, and the core pays for it as it goes. A plan the game would not build comes
        back with accepted False and a reason. A bad param, such as an unknown block, raises
        RemoteError with INVALID_PARAMS, and so does no map, with NO_GAME.

        The plugin refuses a plan for another episode than the loaded map's, which raises
        RemoteError with MAP_ENDED. `episode` defaults to the last one this client read.
        """
        params = {
            "block": block,
            "x": x,
            "y": y,
            "rotation": rotation,
            "episode": self._episode_param(episode),
        }
        return parse_place_result(self.call("place", params))

    def remove(self, x: int, y: int, episode: int | None = None) -> RemoveResult:
        """Ask the game to deconstruct the building on tile (x, y), under its normal rules.

        It runs no ticks. An accepted plan is only queued: the team's builder takes the building
        down during later steps, and the core is refunded as it goes. A request the game would
        not carry out, such as an empty tile or the core, comes back with accepted False and a
        reason. A bad param raises RemoteError with INVALID_PARAMS, and no map raises it with
        NO_GAME. As for `place`, another episode raises it with MAP_ENDED.
        """
        params = {"x": x, "y": y, "episode": self._episode_param(episode)}
        return parse_remove_result(self.call("remove", params))

    def rotate(self, x: int, y: int, rotation: int, episode: int | None = None) -> RotateResult:
        """Turn the building on tile (x, y) to face `rotation`, the way a player's rotate key does.

        It takes effect at once and runs no ticks. A building that cannot turn, an empty tile or
        another team's building comes back with accepted False and a reason. A bad param raises
        RemoteError with INVALID_PARAMS, and no map raises it with NO_GAME. As for `place`, another
        episode raises it with MAP_ENDED.
        """
        params = {"x": x, "y": y, "rotation": rotation, "episode": self._episode_param(episode)}
        return parse_rotate_result(self.call("rotate", params))

    def _read_exactly(self, count: int) -> bytes:
        chunks: list[bytes] = []
        remaining = count
        while remaining > 0:
            chunk = self._sock.recv(min(remaining, _RECV_CHUNK_BYTES))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        return b"".join(chunks)


STEP_MEMBERS = ("tick", "game_over", "winner")
"""The step result's members, in the protocol's order."""


def parse_step_result(result: Any) -> StepReply:
    """Return the step reply, or raise ProtocolError if the result is malformed.

    Besides the shape, it checks that a winner comes with a game over and only with one.
    """
    if not isinstance(result, dict) or tuple(result) != STEP_MEMBERS:
        raise envelope.ProtocolError(
            "the step result must be an object with the members tick, game_over and winner, in "
            f"that order, got {result!r}"
        )
    tick = result["tick"]
    if isinstance(tick, bool) or not isinstance(tick, int) or tick < 0:
        raise envelope.ProtocolError(
            f"the step result's tick must be a whole number of ticks, got {tick!r}"
        )
    game_over = result["game_over"]
    if not isinstance(game_over, bool):
        raise envelope.ProtocolError(
            f"the step result's game_over must be true or false, got {game_over!r}"
        )
    winner = result["winner"]
    if game_over and (not isinstance(winner, str) or not winner):
        raise envelope.ProtocolError(
            f"the step result's winner must be a team's name after a game over, got {winner!r}"
        )
    if not game_over and winner is not None:
        raise envelope.ProtocolError(
            f"the step result's winner must be null while the game is not over, got {winner!r}"
        )
    return StepReply(tick=tick, game_over=game_over, winner=winner)


def parse_reset_result(result: Any) -> ResetResult:
    """Return the reset reply, or raise ProtocolError if it is malformed.

    Besides the shape, it checks what a reset promises: the seed is in range, the mode is one the
    plugin takes, and the first observation is at tick 0.
    """
    if not isinstance(result, dict) or tuple(result) != (
        "map",
        "seed",
        "settings",
        "observation",
    ):
        raise envelope.ProtocolError(
            "the reset result must be an object with the members map, seed, settings and "
            f"observation, in that order, got {result!r}"
        )
    map_name = result["map"]
    if not isinstance(map_name, str) or not map_name:
        raise envelope.ProtocolError(f"the reset result's map must be a name, got {map_name!r}")
    seed = result["seed"]
    if isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed <= MAX_SEED:
        raise envelope.ProtocolError(
            f"the reset result's seed must be an integer from 0 to {MAX_SEED}, got {seed!r}"
        )
    settings = result["settings"]
    if not isinstance(settings, dict) or tuple(settings) not in (("mode",), ("mode", "ground")):
        raise envelope.ProtocolError(
            "the reset result's settings must be an object with the member mode, and ground "
            f"after it when ground was asked for, got {settings!r}"
        )
    if settings.get("ground", True) is not True:
        raise envelope.ProtocolError(
            f"the reset result's settings has ground only when it is true, got {settings!r}"
        )
    if settings["mode"] not in MODES:
        raise envelope.ProtocolError(
            f"the reset result's mode must be one of {', '.join(MODES)}, got {settings['mode']!r}"
        )
    observation = parse_observation(result["observation"], first=True)
    if observation.tick != 0:
        raise envelope.ProtocolError(
            f"the reset result's observation must be at tick 0, got tick {observation.tick}"
        )
    if ("ground" in settings) != (observation.ground is not None):
        raise envelope.ProtocolError(
            "the reset result's observation has ground exactly when its settings do, got "
            f"settings {settings!r}"
        )
    return ResetResult(map=map_name, seed=seed, settings=dict(settings), observation=observation)


def parse_place_result(result: Any) -> PlaceResult:
    """Return the place result, or raise ProtocolError if it is malformed.

    An accepted plan has the one member accepted, set to true. A refused one has accepted, set to
    false, then a non-empty reason, in that order.
    """
    accepted, reason = _parse_outcome(result, "place")
    return PlaceResult(accepted=accepted, reason=reason)


def parse_remove_result(result: Any) -> RemoveResult:
    """Return the remove result, or raise ProtocolError if it is malformed. Same shape as place."""
    accepted, reason = _parse_outcome(result, "remove")
    return RemoveResult(accepted=accepted, reason=reason)


def parse_rotate_result(result: Any) -> RotateResult:
    """Return the rotate result, or raise ProtocolError if it is malformed. Same shape as place."""
    accepted, reason = _parse_outcome(result, "rotate")
    return RotateResult(accepted=accepted, reason=reason)


def _parse_outcome(result: Any, method: str) -> tuple[bool, str | None]:
    """Read the accepted flag and reason that place, remove and rotate all reply with."""
    if not isinstance(result, dict):
        raise envelope.ProtocolError(f"the {method} result must be an object, got {result!r}")
    accepted = result.get("accepted")
    if not isinstance(accepted, bool):
        raise envelope.ProtocolError(
            f"the {method} result's accepted must be true or false, got {accepted!r}"
        )
    expected = ("accepted",) if accepted else ("accepted", "reason")
    if tuple(result) != expected:
        raise envelope.ProtocolError(
            f"the {method} result must have the members {', '.join(expected)}, in that order, "
            f"got {result!r}"
        )
    if accepted:
        return True, None
    reason = result["reason"]
    if not isinstance(reason, str) or not reason:
        raise envelope.ProtocolError(
            f"the {method} result's reason must be a non-empty string, got {reason!r}"
        )
    return False, reason


def _fail(where: str, rule: str, value: Any) -> envelope.ProtocolError:
    return envelope.ProtocolError(f"the observation's {where} must be {rule}, got {value!r}")


def _object(value: Any, where: str, members: tuple[str, ...]) -> dict[str, Any]:
    """Check that a value is an object with exactly these members, in this order."""
    if not isinstance(value, dict):
        raise _fail(where, "an object", value)
    if tuple(value) != members:
        raise _fail(where, f"an object with the members {', '.join(members)}, in that order", value)
    return value


def _whole(value: Any, where: str) -> int:
    """A JSON integer of 0 or more. A bool is not one, though Python counts it as an int."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise _fail(where, "a whole number", value)
    return value


def _number(value: Any, where: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise _fail(where, "a number", value)
    return float(value)


def _list(value: Any, where: str) -> list[Any]:
    if not isinstance(value, list):
        raise _fail(where, "an array", value)
    return value


def _name(value: Any, where: str) -> str:
    if not isinstance(value, str) or not value:
        raise _fail(where, "a non-empty string", value)
    return value


def _flag(value: Any, where: str) -> bool:
    if not isinstance(value, bool):
        raise _fail(where, "true or false", value)
    return value


def _parse_enemy(value: Any, where: str) -> Enemy:
    enemy = _object(value, where, ("type", "team", "count"))
    count = _whole(enemy["count"], f"{where} count")
    if count == 0:
        raise _fail(f"{where} count", "above zero", count)
    return Enemy(
        type=_name(enemy["type"], f"{where} type"),
        team=_name(enemy["team"], f"{where} team"),
        count=count,
    )


def _parse_coming_wave(value: Any, where: str, number: int) -> ComingWave:
    wave = _object(value, where, ("number", "enemies"))
    if _whole(wave["number"], f"{where} number") != number:
        raise _fail(f"{where} number", f"{number}, counting up from the wave", wave["number"])
    raw = _list(wave["enemies"], f"{where} enemies")
    enemies = tuple(_parse_enemy(entry, f"{where} enemy {i}") for i, entry in enumerate(raw))
    for i in range(1, len(enemies)):
        before, after = enemies[i - 1], enemies[i]
        if (before.type, before.team) >= (after.type, after.team):
            raise envelope.ProtocolError(
                f"the observation's {where} enemies must be sorted by type and then team, with no "
                f"pair twice, but enemy {i} ({after.type}, {after.team}) comes after "
                f"({before.type}, {before.team})"
            )
    return ComingWave(number=number, enemies=enemies)


def _parse_wave(value: Any) -> Wave:
    wave = _object(value, "wave", ("number", "countdown_ticks", "counting", "coming"))
    number = _whole(wave["number"], "wave number")
    raw = _list(wave["coming"], "wave coming")
    if len(raw) != COMING_WAVES:
        raise _fail("wave coming", f"an array of {COMING_WAVES} waves", raw)
    return Wave(
        number=number,
        countdown_ticks=_whole(wave["countdown_ticks"], "wave countdown_ticks"),
        counting=_flag(wave["counting"], "wave counting"),
        coming=tuple(
            _parse_coming_wave(entry, f"coming wave {i}", number + i) for i, entry in enumerate(raw)
        ),
    )


def _parse_core(value: Any) -> Core | None:
    if value is None:
        return None
    core = _object(value, "core", ("block", "x", "y", "health", "items"))
    raw_items = core["items"]
    if not isinstance(raw_items, dict):
        raise _fail("core items", "an object", raw_items)
    items: dict[str, int] = {}
    for item, amount in raw_items.items():
        name = _name(item, "core item name")
        count = _whole(amount, f"core item {name}")
        if count == 0:
            raise _fail(f"core item {name}", "above zero", amount)
        items[name] = count
    return Core(
        block=_name(core["block"], "core block"),
        x=_whole(core["x"], "core x"),
        y=_whole(core["y"], "core y"),
        health=_number(core["health"], "core health"),
        items=items,
    )


_BUILDING_MEMBERS = ("block", "x", "y", "rotation", "health", "team")


def _parse_building(value: Any, index: int) -> Building:
    where = f"building {index}"
    entry = _object(value, where, _BUILDING_MEMBERS)
    rotation = _whole(entry["rotation"], f"{where} rotation")
    if rotation > 3:
        raise _fail(f"{where} rotation", "from 0 to 3", rotation)
    return Building(
        block=_name(entry["block"], f"{where} block"),
        x=_whole(entry["x"], f"{where} x"),
        y=_whole(entry["y"], f"{where} y"),
        rotation=rotation,
        health=_number(entry["health"], f"{where} health"),
        team=_name(entry["team"], f"{where} team"),
    )


_UNIT_MEMBERS = ("type", "x", "y", "health", "team")


def _parse_unit(value: Any, index: int) -> Unit:
    where = f"unit {index}"
    entry = _object(value, where, _UNIT_MEMBERS)
    return Unit(
        type=_name(entry["type"], f"{where} type"),
        x=_number(entry["x"], f"{where} x"),
        y=_number(entry["y"], f"{where} y"),
        health=_number(entry["health"], f"{where} health"),
        team=_name(entry["team"], f"{where} team"),
    )


def _unit_key(unit: Unit) -> tuple[float, float, str, str, float]:
    return (unit.y, unit.x, unit.type, unit.team, unit.health)


def parse_observation(
    result: Any, *, with_episode: bool = True, first: bool = False
) -> Observation:
    """Return the observation from an observe result, or raise ProtocolError if it is malformed.

    The plugin's result ends with the `episode` member. An observation the adapter handed out has
    none, and `with_episode=False` reads that shape instead.

    Only a reset's own observation can hold `ground`, which `first=True` allows. An observation
    the adapter handed out may be that one, so `with_episode=False` allows it too. Either way it
    is refused after tick 0. The plugin does not send `ground` yet, so protocol.md does not
    describe it: `Ground` and `_parse_ground` do.

    It checks the shape games/mindustry/protocol.md gives, member order included, since a
    seeded run's observations are compared byte for byte. It also checks the orders the reference
    sets: the buildings in tile order, row by row, with no tile twice; the units by position, then
    type, team and health; and each coming wave's enemies by type and then team.
    """
    members: tuple[str, ...] = ("tick", "team", "wave", "core", "buildings", "units")
    with_ground = (first or not with_episode) and isinstance(result, dict) and "ground" in result
    if with_ground:
        members = (*members, "ground")
    observation = _object(result, "result", (*members, "episode") if with_episode else members)
    tick = _whole(observation["tick"], "tick")
    if with_ground and tick != 0:
        raise _fail("ground", "left out after tick 0", f"it at tick {tick}")
    raw_buildings = _list(observation["buildings"], "buildings")
    buildings = tuple(_parse_building(entry, i) for i, entry in enumerate(raw_buildings))
    for i in range(1, len(buildings)):
        before, after = buildings[i - 1], buildings[i]
        if (before.y, before.x) >= (after.y, after.x):
            raise envelope.ProtocolError(
                f"the observation's buildings must be in tile order, by y then x, with no tile "
                f"twice, but building {i} at ({after.x}, {after.y}) comes after one at "
                f"({before.x}, {before.y})"
            )
    raw_units = _list(observation["units"], "units")
    units = tuple(_parse_unit(entry, i) for i, entry in enumerate(raw_units))
    for i in range(1, len(units)):
        if _unit_key(units[i - 1]) > _unit_key(units[i]):
            raise envelope.ProtocolError(
                f"the observation's units must be sorted by y, x, type, team and health, but "
                f"unit {i} {units[i]} comes after {units[i - 1]}"
            )
    return Observation(
        tick=tick,
        team=_name(observation["team"], "team"),
        wave=_parse_wave(observation["wave"]),
        core=_parse_core(observation["core"]),
        buildings=buildings,
        units=units,
        episode=_whole(observation["episode"], "episode") if with_episode else None,
        ground=_parse_ground(observation["ground"]) if with_ground else None,
    )


def _parse_ground(value: Any) -> Ground:
    """Read the ground member, and check its tiles fit its size and name only its items."""
    ground = _object(value, "ground", ("width", "height", "items", "tiles"))
    width = _positive(ground["width"], "ground width")
    height = _positive(ground["height"], "ground height")
    items = _list(ground["items"], "ground items")
    if not all(isinstance(item, str) and item for item in items) or len(set(items)) != len(items):
        raise _fail("ground items", "a list of distinct item names", items)
    text = ground["tiles"]
    try:
        if not isinstance(text, str):
            raise ValueError
        tiles = base64.b64decode(text, validate=True)
    except ValueError:
        raise _fail("ground tiles", "a base64 string", text) from None
    if len(tiles) != width * height:
        raise _fail("ground tiles", f"{width * height} bytes ({width} by {height})", len(tiles))
    if any(tile >> 1 > len(items) for tile in set(tiles)):
        raise _fail("ground tiles", f"item indexes up to {len(items)}", "a larger one")
    return Ground(width=width, height=height, items=tuple(items), tiles=tiles)


def _positive(value: Any, where: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise _fail(where, "a whole number of 1 or more", value)
    return value
