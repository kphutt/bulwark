"""Integration tests that a run with drills, belts and routers replays, on a real server.

They are marked `integration`, so a plain pytest run and the hooks leave them out. See conftest.py
for the command that runs them.

A drill hands its ore to the blocks that touch it in turn, and a router does the same with what it
holds. The turn follows the building's list of neighbours. In Mindustry v160.8 that list came out
of a set ordered by the JVM's identity hashes, so it differed from run to run, and a run whose
drills touched two belt tiles rarely replayed. The plugin's `Proximity` class now makes the same
builds give the same order. The bridge doc's "A fourth finding: the order of a building's
neighbours" has the measurements.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path

import pytest

from bulwark_core.events import read_events
from bulwark_core.loop import LoopSettings
from bulwark_mindustry import client, envelope, server
from bulwark_mindustry.agents import ScriptedAgent
from bulwark_mindustry.client import BridgeClient

from .conftest import RunningServer, new_server_folder, start_server
from .test_bridge_integration import run_script
from .test_recorded_run_integration import record, replay

pytestmark = pytest.mark.integration

MAP = "Fork"

LOOP = LoopSettings(steps_per_decision=300, max_steps=24_000)
"""Long enough to build the whole plan and for wave 1, at tick 14,400, to reach the guns."""

AT_ONCE = 12
"""The most blocks the agent asks for in one decision."""

COST = {"conveyor": 1, "router": 3, "mechanical-drill": 12, "duo": 35}
"""What each block costs in copper, the only item the agent counts."""

PLAN = (
    # The main belt: north past the copper ore, then west into the core.
    *(("conveyor", 154, y, 1) for y in range(35, 50)),
    *(("conveyor", x, 50, 2) for x in range(154, 147, -1)),
    # Four drills, two on each side of it. Each touches two of its tiles.
    ("mechanical-drill", 152, 38, 0),
    ("mechanical-drill", 155, 38, 0),
    ("mechanical-drill", 152, 36, 0),
    ("mechanical-drill", 155, 36, 0),
    # A second belt on the far side of the two western drills, which joins the main one.
    *(("conveyor", 151, y, 1) for y in range(36, 41)),
    *(("conveyor", x, 41, 0) for x in range(151, 154)),
    # Two routers in the main belt, each feeding a gun on both sides.
    ("router", 154, 44, 0),
    ("duo", 153, 44, 0),
    ("duo", 155, 44, 0),
    ("router", 154, 47, 0),
    ("duo", 153, 47, 0),
    ("duo", 155, 47, 0),
)
"""The blocks to build, in order: block, x, y, rotation. A router replaces the belt tile under it.
The ore is where Fork at seed 0 lays it."""


class BeltAgent:
    """Asks for the first blocks of PLAN that do not stand and that the core can pay for."""

    def decide(self, observation: bytes) -> Sequence[bytes]:
        seen = client.parse_observation(
            envelope.decode_json(observation, "the observation"), with_episode=False
        )
        if seen.core is None:
            return []
        copper = seen.core.items.get("copper", 0)
        standing = {(b.x, b.y): b.block for b in seen.buildings if b.team == seen.team}
        replaced = {(x, y) for block, x, y, _ in PLAN if block == "router"}
        actions: list[bytes] = []
        for block, x, y, rotation in PLAN:
            there = standing.get((x, y))
            if there == block or (there == "router" and (x, y) in replaced):
                continue
            copper -= COST[block]
            if copper < 0 or len(actions) == AT_ONCE:
                break
            action = {"type": "place", "block": block, "x": x, "y": y, "rotation": rotation}
            actions.append(json.dumps(action).encode())
        return actions


def test_a_run_with_drills_belts_and_routers_replays_on_a_used_server_and_on_a_fresh_one(
    plugin_jar: Path, tmp_path: Path
) -> None:
    with start_server(plugin_jar, new_server_folder(tmp_path / "first")) as first:
        folder = record(first.port, BeltAgent(), tmp_path / "runs", MAP, LOOP).folder
        at_once = replay(first.port, folder)
        # Another map and another agent, to the loss of the core, before the next replay.
        record(first.port, ScriptedAgent(), tmp_path / "others")
        after_another_game = replay(first.port, folder)
    with start_server(plugin_jar, new_server_folder(tmp_path / "second")) as second:
        fresh = replay(second.port, folder)

    # The run is worth replaying: the whole plan stood, and an enemy came.
    entries = read_events(folder).entries
    seen = [
        client.parse_observation(
            envelope.decode_json(entry.data, "the observation"), with_episode=False
        )
        for entry in entries
        if entry.kind == "observation" and entry.data is not None
    ]
    wanted = {(x, y): block for block, x, y, _ in PLAN}
    assert any(
        wanted.items() <= {(b.x, b.y): b.block for b in observation.buildings}.items()
        for observation in seen
    ), "the whole plan never stood"
    assert any(unit.team != o.team for o in seen for unit in o.units), "no enemy ever came"

    replays = {
        "at once": at_once,
        "after another game": after_another_game,
        "on a fresh server": fresh,
    }
    assert {name: r.mismatch for name, r in replays.items()} == dict.fromkeys(replays)
    assert {r.checked for r in replays.values()} == {len(entries)}


NEIGHBOURS = """
var out = "";
Team.sharded.data().buildings.each(b => {
  out += b.block.name + "@" + b.tile.x + "," + b.tile.y + ":";
  b.proximity.each(n => {out += n.tile.x + "," + n.tile.y + " "});
  out += "|"
});
out
"""
"""Lists each of the player's buildings with its neighbours' positions, in the list's order."""


def neighbours_of_a_drill_base(
    running: RunningServer, bridge: BridgeClient
) -> dict[str, list[str]]:
    """Reset Fork, build PLAN without its routers and guns, and list every building's neighbours."""
    bridge.reset(MAP, 0)
    for block, x, y, rotation in PLAN[:-6]:
        assert bridge.place(block, x, y, rotation).accepted, (block, x, y)
    bridge.step(3000)
    listed = run_script(running, " ".join(NEIGHBOURS.split()))
    rows = (row.split(":") for row in listed.split("|") if row.strip())
    return {building.strip(): places.split() for building, places in rows}


def test_the_same_builds_give_every_building_its_neighbours_in_the_same_order(
    bridge: BridgeClient, mindustry_server: RunningServer, plugin_jar: Path, tmp_path: Path
) -> None:
    try:
        bases = [neighbours_of_a_drill_base(mindustry_server, bridge) for _ in range(3)]
    finally:
        bridge.reset(server.DEFAULT_MAP, 0)
    with (
        start_server(plugin_jar, new_server_folder(tmp_path / "second")) as second,
        BridgeClient.connect(second.port) as other,
    ):
        bases += [neighbours_of_a_drill_base(second, other) for _ in range(2)]

    first = bases[0]
    drills = [places for name, places in first.items() if name.startswith("mechanical-drill@")]
    assert len(drills) == 4
    assert all(len(places) >= 2 for places in drills), "a drill has fewer than two neighbours"
    # Every base has the same buildings, each with the same neighbours, so only their order is left.
    members = [{name: sorted(places) for name, places in base.items()} for base in bases]
    assert members == [members[0]] * len(bases)
    reordered = [
        sorted(name for name, places in base.items() if places != first[name]) for base in bases
    ]
    assert reordered == [[]] * len(bases)


ITERATORS = """
var field = function(c, n) {
  var f = java.lang.Class.forName(c).getDeclaredField(n); f.setAccessible(true); return f };
var kinds = function(c, n) {
  var set = field(c, n).get(null);
  var one = field("arc.struct.ObjectSet", "iterator1").get(set).getClass().getName();
  var two = field("arc.struct.ObjectSet", "iterator2").get(set).getClass().getName();
  return one + " " + two };
kinds("mindustry.gen.Building", "tmpTiles") + " " + kinds("mindustry.world.Tile", "tileSet")
"""
"""Names the class of both iterators of both sets."""


def test_both_sets_hold_the_plugins_iterators(mindustry_server: RunningServer) -> None:
    # Checked apart from the runs above, which pass without the second set's iterators.
    kinds = run_script(mindustry_server, " ".join(ITERATORS.split())).split()
    assert kinds == ["bulwark.mindustry.Proximity$ByPosition"] * 4
