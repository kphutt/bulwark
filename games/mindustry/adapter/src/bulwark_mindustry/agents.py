"""Scripted Mindustry agents: the roadmap's baseline, and an agent that sends nothing.

    from bulwark_mindustry.agents import IdleAgent, ScriptedAgent
    episode = run_episode(adapter, ScriptedAgent(), scorer=MindustryScorer(), map="Maze", ...)

Both read the observation the adapter hands out and return actions in the adapter's schema, so
they run through the core loop like any other agent.

`IdleAgent` sends no actions. It is the do-nothing baseline a scripted run is compared with.

`ScriptedAgent` defends the core with the 200 copper it starts with. Maze, the map it is laid out
for, has copper ore, but an observation says where only when the reset asks for the ground, and the
agent does not mine it. So it builds no drills and no turrets, and gets no more copper. Two things
still fight.

- The builder. The plugin makes one builder unit, of the core's own unit type, with the first
  accepted `place`, and again with the next accepted `place` after it dies. It shoots at enemies in
  range while it has nothing to build, and its gun reaches farther than a dagger's.
- Walls. A ground unit that has a building of the agent's team in range stops and shoots it. So a
  shield of walls a few tiles in front of the core stops the daggers there, out of range of the
  core and out of range of a builder parked behind the shield, and the builder shoots them down.
  The shield is three walls deep on the daggers' line of fire, so one that falls leaves standing
  wall behind it. A wall placed in the middle of a fight is wasted, because a new site has almost
  no health until its build ends, so the agent spends its copper on walls between fights.

The builder never parks itself. While it has a block to build or remove, the game's builder AI
holds it about 25.5 tiles from that block, moving it only straight toward the block or straight
away from it, and it stays wherever its last build left it. So every build moves it along a line,
and the agent picks the line that ends at the builder's post: it places a conveyor on the line
from the builder through the post, the layout's aim distance, 21.4 tiles, beyond the post. That is
less than 25.5 because a conveyor is built as soon as it is in reach, and the builder then coasts
on. If a conveyor already stands on that tile, the agent removes it instead, which pulls the
builder the same way and costs nothing. A conveyor is not solid, and neither daggers nor crawlers
aim at it, so it costs the enemy's path nothing.

Each decision, in order:

1. With no core, send nothing: no builder can be made.
2. Count the enemy: any unit of another team within the layout's quiet distance of the core's
   center. With none, the core is quiet, and steps 3 and 4 run. With one, they are skipped.
3. When quiet, place each shield wall that is missing, or is still a construction site, innermost
   first, while the copper left is at least a wall's cost plus 1 copper, the cost of a conveyor.
   Each wall placed takes its cost off the copper left.
4. When quiet, and only if step 3 could pay for every missing wall, remove each shield wall that
   stands with less than the layout's renewal health, innermost first, while the copper left
   covers a new wall's cost less the half its removal gives back, plus 1 copper. Start from what
   step 3 left, and take that net cost off for each removal. The next decision finds the wall
   missing and places it.
5. If steps 3 and 4 sent nothing, deal with the builder, and never send a place the copper cannot
   pay for. With no builder, place a conveyor on the first spare tile that no building of any
   team is listed at: its build makes one. With a builder within the layout's tolerance of its
   post, send nothing. Otherwise aim it as above: remove our conveyor from the aimed tile if one
   stands there, else place one.

The agent keeps no state between decisions: each one is worked out from the observation alone,
so a recorded run's decisions can be checked against its logged observations.
"""

from __future__ import annotations

import json
import math
from collections.abc import Sequence
from dataclasses import dataclass

from bulwark_mindustry import client, envelope

__all__ = ["MAZE", "IdleAgent", "Layout", "Plan", "ScriptedAgent", "decide"]


CONVEYOR_COST = 1
"""The copper a conveyor costs. The shield work keeps this much back, so a conveyor can always be
placed after it."""


@dataclass(frozen=True)
class Plan:
    """One block to keep on a tile: its block name and the tile `place` takes."""

    block: str
    x: int
    y: int


@dataclass(frozen=True)
class Layout:
    """Where one map's defence goes. Every tile is in the protocol's tile coordinates."""

    shield: tuple[Plan, ...]
    """The walls in front of the core, placed in this order."""

    post: tuple[float, float]
    """Where the builder should stand: behind the shield, in its gun's range of the daggers the
    shield stops."""

    tolerance: float
    """How far, in tiles, the builder may stand from `post` before the agent moves it."""

    spare: tuple[tuple[int, int], ...]
    """Tiles for a 1-copper conveyor, which makes a new builder when there is none.

    The agent skips a spare tile that any building, of any team, is listed at. The observation
    gives no block sizes, so it cannot see a tile that a larger block covers from another tile.
    A layout must keep its spare tiles clear of blocks bigger than one tile, or the agent sends a
    `place` there that the game refuses, every decision."""

    wall_cost: int
    """The copper one shield wall costs. The observation carries no block costs."""

    renew_below: float
    """A shield wall that stands with less health than this is removed and placed again. Removing
    a block returns half its cost whatever its health, so this is what half the cost buys."""

    quiet_distance: float
    """The core counts as quiet only while no enemy unit is within this many tiles of its center.
    The observation carries no full health, so the agent cannot tell a fight from it."""

    aim_distance: float
    """How far, in tiles, beyond `post` the agent places the conveyor that pulls a strayed builder
    back, on the line from the builder through the post."""


MAZE = Layout(
    shield=(
        Plan("copper-wall-large", 113, 85),
        Plan("copper-wall-large", 115, 86),
        Plan("copper-wall-large", 117, 86),
    ),
    post=(107.0, 89.0),
    tolerance=3.0,
    spare=tuple((x, 80) for x in range(100, 108)),
    wall_cost=24,
    renew_below=640.0,
    quiet_distance=50.0,
    aim_distance=21.4,
)
"""Maze's layout. The core, a 3 by 3 shard at (111, 84), is reached from the east along y 84 to
89. The daggers shoot from x 115.6 to 130.6 along y 89, and their shots at the core's center cross
the first two walls. The shield is three large walls of 24 copper each, innermost first. Each
covers its tile and the next one right and up: x 113 to 114 and y 85 to 86, x 115 to 116 and y 86
to 87, and x 117 to 118 and y 86 to 87. A large wall has 1,280 health, and one under 640 is worth
renewing: the 12 copper a removal returns buys that much. On this map the last decision before a
fight sees the nearest enemy 44 to 49 tiles from the core, and the one before it 52 or more, so 50
tiles marks a fight. The builder's post is 4 tiles west of the core's center and 5 north. A
conveyor aimed 21.4 tiles beyond it pulls a strayed builder back onto it.
Measured on seed 0 with the plugin of protocol version 1."""


def _place(plan: Plan) -> dict[str, object]:
    return {"type": "place", "block": plan.block, "x": plan.x, "y": plan.y, "rotation": 0}


def _remove(plan: Plan) -> dict[str, object]:
    return {"type": "remove", "x": plan.x, "y": plan.y}


def _near_enemy(layout: Layout, observation: client.Observation, core: client.Core) -> bool:
    return any(
        unit.team != observation.team
        and math.dist((unit.x, unit.y), (core.x, core.y)) <= layout.quiet_distance
        for unit in observation.units
    )


def decide(layout: Layout, observation: client.Observation) -> list[dict[str, object]]:
    """Return the actions for one observation, as the module doc's steps set out."""
    core = observation.core
    if core is None:
        return []
    copper = core.items.get("copper", 0)
    health = {
        (b.x, b.y, b.block): b.health for b in observation.buildings if b.team == observation.team
    }
    ours = {(b.x, b.y): b.block for b in observation.buildings if b.team == observation.team}
    actions: list[dict[str, object]] = []
    if not _near_enemy(layout, observation, core):
        keep = CONVEYOR_COST
        missing = [p for p in layout.shield if ours.get((p.x, p.y)) != p.block]
        paid = True
        for plan in missing:
            if copper < layout.wall_cost + keep:
                paid = False
            else:
                actions.append(_place(plan))
                copper -= layout.wall_cost
        if paid:
            net = layout.wall_cost - layout.wall_cost // 2
            for plan in layout.shield:
                worn = (
                    health.get((plan.x, plan.y, plan.block), layout.renew_below)
                    < layout.renew_below
                )
                if worn and copper >= net + keep:
                    actions.append(_remove(plan))
                    copper -= net
    if actions:
        return actions
    builders = [unit for unit in observation.units if unit.team == observation.team]
    if not builders:
        return _place_conveyor(layout, observation, copper)
    # The plugin keeps one builder, and no other unit of the team can be made with copper alone.
    builder = builders[0]
    distance = math.dist((builder.x, builder.y), layout.post)
    if distance <= layout.tolerance:
        return []
    scale = layout.aim_distance / distance
    x = round(layout.post[0] + (layout.post[0] - builder.x) * scale)
    y = round(layout.post[1] + (layout.post[1] - builder.y) * scale)
    if ours.get((x, y)) == "conveyor":
        return [{"type": "remove", "x": x, "y": y}]
    return _place_conveyor(layout, observation, copper, (x, y))


def _place_conveyor(
    layout: Layout,
    observation: client.Observation,
    copper: int,
    tile: tuple[int, int] | None = None,
) -> list[dict[str, object]]:
    """Place a conveyor on `tile`, or with none given on the first spare tile no building is
    listed at. Send nothing if the copper cannot pay for it."""
    if copper < CONVEYOR_COST:
        return []
    if tile is None:
        taken = {(b.x, b.y) for b in observation.buildings}
        free = [spare for spare in layout.spare if spare not in taken]
        if not free:
            return []
        tile = free[0]
    return [{"type": "place", "block": "conveyor", "x": tile[0], "y": tile[1], "rotation": 0}]


def encode_action(action: dict[str, object]) -> bytes:
    """Return an action as the adapter takes it: compact UTF-8 JSON."""
    return json.dumps(action, separators=(",", ":")).encode("utf-8")


class ScriptedAgent:
    """The scripted baseline: a wall shield and a builder held at its post, as the module doc says.

    Raises ProtocolError on an observation that is not the object the protocol gives.
    """

    def __init__(self, layout: Layout = MAZE) -> None:
        self.layout = layout

    def decide(self, observation: bytes) -> Sequence[bytes]:
        parsed = client.parse_observation(
            envelope.decode_json(observation, "the observation"), with_episode=False
        )
        return [encode_action(action) for action in decide(self.layout, parsed)]


class IdleAgent:
    """An agent that sends no actions: the do-nothing baseline."""

    def decide(self, observation: bytes) -> Sequence[bytes]:
        return []
