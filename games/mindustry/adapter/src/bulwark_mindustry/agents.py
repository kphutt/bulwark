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

The builder never parks itself. While it builds, the game's builder AI holds it a set distance
from the plan, about 25 tiles, and backs it off if it is closer, and it stays wherever its last
build left it. So the agent keeps one wall, the anchor, about 25 tiles from the builder's post,
on the far side of it. Building or removing the anchor pulls the builder back to its post. When
the builder has strayed, the agent removes the anchor if it stands, and places it if it does not.

Each decision, in order:

1. With no core, send nothing: no builder can be made.
2. Place each shield wall that is missing, or is still a construction site.
3. With no builder, make one: place the anchor if it is not up, and if it is, a conveyor, which
   costs 1 copper, on the first spare tile that no building of any team is listed at.
4. With a builder that is more than the layout's tolerance from its post and no shield wall to
   place, move it: remove the anchor if it stands, and place it otherwise.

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
    """Tiles for a 1-copper conveyor, which makes a new builder when nothing else is due.

    The agent skips a spare tile that any building, of any team, is listed at. The observation
    gives no block sizes, so it cannot see a tile that a larger block covers from another tile.
    A layout must keep its spare tiles clear of blocks bigger than one tile, or the agent sends a
    `place` there that the game refuses, every decision."""


MAZE = Layout(
    shield=(
        Plan("copper-wall-large", 114, 82),
        Plan("copper-wall-large", 114, 84),
        Plan("copper-wall-large", 114, 86),
    ),
    anchor=Plan("copper-wall", 131, 84),
    post=(107.0, 89.0),
    tolerance=3.0,
    spare=tuple((x, 80) for x in range(100, 108)),
)
"""Maze's layout. The core, a 3 by 3 shard at (111, 84), is reached from the east along y 84 to
89. The shield covers x 114 to 115 and y 82 to 87, three large walls of 24 copper each. Daggers
stop about 6 tiles east of it, and the builder's post is 4 tiles west of the core's center and 5
north. The anchor, 6 copper, stands 24 tiles east of the post, so its build leaves the builder
there. Measured on seed 0 with the plugin of protocol version 1."""


def _place(plan: Plan) -> dict[str, object]:
    return {"type": "place", "block": plan.block, "x": plan.x, "y": plan.y, "rotation": 0}


def _remove(plan: Plan) -> dict[str, object]:
    return {"type": "remove", "x": plan.x, "y": plan.y}


def decide(layout: Layout, observation: client.Observation) -> list[dict[str, object]]:
    """Return the actions for one observation, as the module doc's steps set out."""
    if observation.core is None:
        return []
    ours = {(b.x, b.y): b.block for b in observation.buildings if b.team == observation.team}
    actions = [_place(plan) for plan in layout.shield if ours.get((plan.x, plan.y)) != plan.block]
    anchor = layout.anchor
    anchor_up = ours.get((anchor.x, anchor.y)) == anchor.block
    builders = [unit for unit in observation.units if unit.team == observation.team]
    if not builders:
        if actions:
            return actions
        if not anchor_up:
            return [_place(anchor)]
        taken = {(b.x, b.y) for b in observation.buildings}
        for x, y in layout.spare:
            if (x, y) not in taken:
                return [{"type": "place", "block": "conveyor", "x": x, "y": y, "rotation": 0}]
        return []
    if actions:
        return actions
    # The plugin keeps one builder, and no other unit of the team can be made with copper alone.
    builder = builders[0]
    if math.dist((builder.x, builder.y), layout.post) <= layout.tolerance:
        return []
    return [_remove(anchor) if anchor_up else _place(anchor)]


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
