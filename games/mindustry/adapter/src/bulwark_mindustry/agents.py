"""Scripted Mindustry agents: the roadmap's baseline, and an agent that sends nothing.

    from bulwark_mindustry.agents import IdleAgent, ScriptedAgent
    episode = run_episode(adapter, ScriptedAgent(), scorer=MindustryScorer(), map="Maze", ...)

Both read the observation the adapter hands out and return actions in the adapter's schema, so
they run through the core loop like any other agent.

`IdleAgent` sends no actions. It is the do-nothing baseline a scripted run is compared with.

`ScriptedAgent` defends the core with what a map with no copper ore allows. Maze, the map it is
laid out for, has sand and no copper ore, so no drill can mine copper and no turret can get ammo:
the 200 copper the core starts with is all there will ever be. Two things still fight.

- The builder. The plugin makes one builder unit, of the core's own unit type, with the first
  accepted `place`, and again with the next accepted `place` after it dies. It shoots at enemies in
  range while it has nothing to build, and its gun reaches farther than a dagger's.
- Walls. A ground unit that has a building of the agent's team in range stops and shoots it. So a
  shield of walls a few tiles in front of the core stops the daggers there, out of range of the
  core and out of range of a builder parked behind the shield, and the builder shoots them down.
  The shield is three walls deep on the daggers' line of fire, so one that falls leaves standing
  wall behind it. A wall placed in the middle of a fight is wasted, because a new site has almost
  no health until its build ends, so the agent spends its copper on walls between fights.

The builder never parks itself. While it builds, the game's builder AI holds it a set distance
from the plan, about 25 tiles, and backs it off if it is closer, and it stays wherever its last
build left it. So the agent keeps one wall, the anchor, about 25 tiles from the builder's post,
on the far side of it. Building or removing the anchor pulls the builder back to its post. When
the builder has strayed, the agent removes the anchor if it stands, and places it if it does not.

Each decision, in order:

1. With no core, send nothing: no builder can be made.
2. Count the enemy: any unit of another team within the layout's quiet distance of the core's
   center. With none, the core is quiet, and steps 3 and 4 run. With one, they are skipped.
3. When quiet, place each shield wall that is missing, or is still a construction site, innermost
   first, while the copper left is at least a wall's cost plus the copper kept for the anchor.
   Each wall placed takes its cost off the copper left.
4. When quiet, and only if step 3 could pay for every missing wall, remove each shield wall that
   stands with less than the layout's renewal health, innermost first, while the copper left
   covers a new wall's cost less the half its removal gives back, plus the copper kept for the
   anchor. Start from what step 3 left, and take that net cost off for each removal. The next
   decision finds the wall missing and places it.
5. If steps 3 and 4 sent nothing, move the builder, and never send a place the copper cannot pay
   for. With no builder, make one: place the anchor if it is not up and there is copper for it,
   and otherwise a conveyor, which costs 1 copper, on the first spare tile that no building of any
   team is listed at. With a builder that is more than the layout's tolerance from its post, remove
   the anchor if it stands, and place it if it does not and there is copper for it.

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


SPARE_COST = 1
"""The copper the spare conveyor costs."""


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

    anchor: Plan
    """The wall whose build pulls the builder to `post`."""

    post: tuple[float, float]
    """Where the builder should stand: behind the shield, in its gun's range of the daggers the
    shield stops."""

    tolerance: float
    """How far, in tiles, the builder may stand from `post` before the agent moves it."""

    spare: tuple[tuple[int, int], ...]
    """Tiles for a 1-copper conveyor, which makes a new builder when the anchor is not affordable.

    The agent skips a spare tile that any building, of any team, is listed at. The observation
    gives no block sizes, so it cannot see a tile that a larger block covers from another tile.
    A layout must keep its spare tiles clear of blocks bigger than one tile, or the agent sends a
    `place` there that the game refuses, every decision."""

    wall_cost: int
    """The copper one shield wall costs. The observation carries no block costs."""

    renew_below: float
    """A shield wall that stands with less health than this is removed and placed again. Removing
    a block returns half its cost whatever its health, so this is what half the cost buys."""

    anchor_cost: int
    """The copper the anchor costs, which step 3 and 4 keep back so the anchor can be placed."""

    quiet_distance: float
    """How far, in tiles, from the core's center an enemy unit must be for the core to count as
    not quiet. The observation carries no full health, so the agent cannot tell a fight from it."""


MAZE = Layout(
    shield=(
        Plan("copper-wall-large", 113, 85),
        Plan("copper-wall-large", 115, 86),
        Plan("copper-wall-large", 117, 86),
    ),
    anchor=Plan("copper-wall", 131, 84),
    post=(107.0, 89.0),
    tolerance=3.0,
    spare=tuple((x, 80) for x in range(100, 108)),
    wall_cost=24,
    renew_below=640.0,
    anchor_cost=6,
    quiet_distance=50.0,
)
"""Maze's layout. The core, a 3 by 3 shard at (111, 84), is reached from the east along y 84 to
89. The daggers shoot from x 115.6 to 130.6 along y 89, and their shots at the core's center cross
the first two walls. The shield is three large walls of 24 copper each, innermost first. Each
covers its tile and the next one right and up: x 113 to 114 and y 85 to 86, x 115 to 116 and y 86
to 87, and x 117 to 118 and y 86 to 87. A large wall has 1,280 health, and one under 640 is worth
renewing: the 12 copper a removal returns buys that much. On this map the last decision before a
fight sees the nearest enemy 44 to 49 tiles from the core, and the one before it 52 or more, so 50
tiles marks a fight. The builder's post is 4 tiles west of the core's center and 5 north. The
anchor, 6 copper, stands 24 tiles east of the post, so its build leaves the builder there.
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
        keep = layout.anchor_cost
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
    anchor = layout.anchor
    anchor_up = ours.get((anchor.x, anchor.y)) == anchor.block
    anchor_affordable = copper >= layout.anchor_cost
    builders = [unit for unit in observation.units if unit.team == observation.team]
    if not builders:
        if not anchor_up and anchor_affordable:
            return [_place(anchor)]
        if copper < SPARE_COST:
            return []
        taken = {(b.x, b.y) for b in observation.buildings}
        for x, y in layout.spare:
            if (x, y) not in taken:
                return [{"type": "place", "block": "conveyor", "x": x, "y": y, "rotation": 0}]
        return []
    # The plugin keeps one builder, and no other unit of the team can be made with copper alone.
    builder = builders[0]
    if math.dist((builder.x, builder.y), layout.post) <= layout.tolerance:
        return []
    if anchor_up:
        return [_remove(anchor)]
    return [_place(anchor)] if anchor_affordable else []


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
        parsed = client.parse_observation(envelope.decode_json(observation, "the observation"))
        return [encode_action(action) for action in decide(self.layout, parsed)]


class IdleAgent:
    """An agent that sends no actions: the do-nothing baseline."""

    def decide(self, observation: bytes) -> Sequence[bytes]:
        return []
