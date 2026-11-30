"""Unit tests for the scripted Mindustry agents. None of them starts a server."""

import json
import math
from typing import Any

import pytest

from bulwark_core.loop import Agent
from bulwark_mindustry import client, envelope
from bulwark_mindustry.adapter import Command, decode_action, encode_observation
from bulwark_mindustry.agents import (
    MAZE,
    IdleAgent,
    Layout,
    Plan,
    ScriptedAgent,
    decide,
    encode_action,
)

from .test_observation import sample

TEAM = "sharded"

LAYOUT = Layout(
    shield=(Plan("copper-wall-large", 20, 10), Plan("copper-wall", 20, 12)),
    anchor=Plan("copper-wall", 40, 10),
    post=(15.0, 10.0),
    tolerance=3.0,
    spare=((5, 5), (6, 5), (7, 5)),
)
"""A small layout, so the rules are tested apart from Maze's tiles."""

SHIELD_UP = [(plan.block, plan.x, plan.y) for plan in LAYOUT.shield]
ANCHOR_UP = [("copper-wall", 40, 10)]


def building(block: str, x: int, y: int, team: str = TEAM) -> client.Building:
    return client.Building(block=block, x=x, y=y, rotation=0, health=100.0, team=team)


def unit(x: float, y: float, team: str = TEAM, kind: str = "alpha") -> client.Unit:
    return client.Unit(type=kind, x=x, y=y, health=150.0, team=team)


def state(
    built: list[tuple[str, int, int]] | None = None,
    units: list[client.Unit] | None = None,
    *,
    core: bool = True,
    others: list[client.Building] | None = None,
) -> client.Observation:
    """An observation with the core at (10, 10), the given own buildings and the given units."""
    buildings = [building(block, x, y) for block, x, y in built or []]
    buildings += others or []
    the_core = None
    if core:
        the_core = client.Core("core-shard", 10, 10, 1100.0, {"copper": 200})
        buildings.append(building("core-shard", 10, 10))
    return client.Observation(
        tick=0,
        team=TEAM,
        wave=client.Wave(number=1, countdown_ticks=100, counting=True, coming=()),
        core=the_core,
        buildings=tuple(buildings),
        units=tuple(units or []),
    )


def place(plan: Plan) -> dict[str, object]:
    return {"type": "place", "block": plan.block, "x": plan.x, "y": plan.y, "rotation": 0}


def conveyor(x: int, y: int) -> dict[str, object]:
    return {"type": "place", "block": "conveyor", "x": x, "y": y, "rotation": 0}


REMOVE_ANCHOR = {"type": "remove", "x": 40, "y": 10}
ON_POST = unit(15.0, 10.0)


def test_with_no_core_the_agent_sends_nothing() -> None:
    assert decide(LAYOUT, state(core=False)) == []
    assert decide(LAYOUT, state(core=False, units=[ON_POST])) == []


def test_the_first_decision_places_the_shield_in_order() -> None:
    assert decide(LAYOUT, state()) == [place(plan) for plan in LAYOUT.shield]


def test_only_the_missing_shield_walls_are_placed() -> None:
    built = [SHIELD_UP[0], *ANCHOR_UP]
    assert decide(LAYOUT, state(built, [ON_POST])) == [place(LAYOUT.shield[1])]


def test_a_shield_wall_still_a_construction_site_is_placed_again() -> None:
    built = [("build2", 20, 10), SHIELD_UP[1], *ANCHOR_UP]
    assert decide(LAYOUT, state(built, [ON_POST])) == [place(LAYOUT.shield[0])]


def test_another_teams_building_on_a_shield_tile_does_not_count() -> None:
    others = [building("copper-wall-large", 20, 10, team="crux")]
    built = [SHIELD_UP[1], *ANCHOR_UP]
    assert decide(LAYOUT, state(built, [ON_POST], others=others)) == [place(LAYOUT.shield[0])]


def test_with_everything_up_and_the_builder_on_its_post_the_agent_waits() -> None:
    assert decide(LAYOUT, state(SHIELD_UP + ANCHOR_UP, [ON_POST])) == []


def test_shield_walls_come_before_moving_a_strayed_builder() -> None:
    strayed = unit(30.0, 30.0)
    assert decide(LAYOUT, state([SHIELD_UP[1], *ANCHOR_UP], [strayed])) == [place(LAYOUT.shield[0])]


@pytest.mark.parametrize(
    ("x", "y"),
    [(18.0, 10.0), (15.0, 7.0), (12.0, 10.0), (15.0 + 3 / math.sqrt(2), 10.0 + 3 / math.sqrt(2))],
)
def test_a_builder_at_the_tolerance_is_on_its_post(x: float, y: float) -> None:
    assert decide(LAYOUT, state(SHIELD_UP + ANCHOR_UP, [unit(x, y)])) == []


@pytest.mark.parametrize(("x", "y"), [(18.01, 10.0), (15.0, 13.01), (10.0, 20.0)])
def test_a_strayed_builder_is_pulled_back_by_removing_the_anchor(x: float, y: float) -> None:
    assert decide(LAYOUT, state(SHIELD_UP + ANCHOR_UP, [unit(x, y)])) == [REMOVE_ANCHOR]


def test_a_strayed_builder_is_pulled_back_by_placing_a_missing_anchor() -> None:
    assert decide(LAYOUT, state(SHIELD_UP, [unit(30.0, 30.0)])) == [place(LAYOUT.anchor)]


def test_an_anchor_that_is_a_construction_site_is_placed_again() -> None:
    built = [*SHIELD_UP, ("build1", 40, 10)]
    assert decide(LAYOUT, state(built, [unit(30.0, 30.0)])) == [place(LAYOUT.anchor)]


def test_only_the_agents_own_unit_counts_as_the_builder() -> None:
    enemy = unit(15.0, 10.0, team="crux", kind="dagger")
    # With only an enemy on the post, there is no builder, so the agent makes one.
    assert decide(LAYOUT, state(SHIELD_UP + ANCHOR_UP, [enemy])) == [conveyor(5, 5)]
    # The builder is found among the enemies, wherever it is listed.
    assert decide(LAYOUT, state(SHIELD_UP + ANCHOR_UP, [enemy, ON_POST])) == []


def test_with_no_builder_the_shield_walls_make_one() -> None:
    assert decide(LAYOUT, state(ANCHOR_UP)) == [place(plan) for plan in LAYOUT.shield]


def test_with_no_builder_and_the_shield_up_a_missing_anchor_makes_one() -> None:
    assert decide(LAYOUT, state(SHIELD_UP)) == [place(LAYOUT.anchor)]


def test_with_no_builder_and_everything_up_a_conveyor_makes_one_on_a_free_spare_tile() -> None:
    assert decide(LAYOUT, state(SHIELD_UP + ANCHOR_UP)) == [conveyor(5, 5)]
    used = [("conveyor", 5, 5)]
    assert decide(LAYOUT, state(SHIELD_UP + ANCHOR_UP + used)) == [conveyor(6, 5)]


@pytest.mark.parametrize("team", ["crux", "derelict"])
def test_a_spare_tile_another_teams_building_is_listed_at_is_taken(team: str) -> None:
    others = [building("copper-wall", 5, 5, team=team)]
    assert decide(LAYOUT, state(SHIELD_UP + ANCHOR_UP, others=others)) == [conveyor(6, 5)]


def test_a_spare_tile_covered_by_a_larger_block_listed_elsewhere_still_looks_free() -> None:
    # The documented limit: a 2 by 2 wall at (4, 4) covers (5, 5), but the observation lists it
    # only at (4, 4) and gives no size, so the agent cannot tell. A layout keeps spares clear.
    built = [*SHIELD_UP, *ANCHOR_UP, ("copper-wall-large", 4, 4)]
    assert decide(LAYOUT, state(built)) == [conveyor(5, 5)]


def test_with_no_builder_and_every_spare_tile_used_the_agent_sends_nothing() -> None:
    used = [("conveyor", x, y) for x, y in LAYOUT.spare]
    assert decide(LAYOUT, state(SHIELD_UP + ANCHOR_UP + used)) == []


def test_every_action_the_agent_sends_is_one_the_adapter_reads() -> None:
    observations = [
        state(),
        state(SHIELD_UP + ANCHOR_UP),
        state(SHIELD_UP + ANCHOR_UP, [unit(30.0, 30.0)]),
        state(SHIELD_UP, [unit(30.0, 30.0)]),
    ]
    for observation in observations:
        for action in decide(LAYOUT, observation):
            data = encode_action(action)
            assert data == json.dumps(action, separators=(",", ":")).encode("utf-8")
            command = decode_action(data)
            assert isinstance(command, Command)
            assert command.method == action["type"]


def maze_observation(**changes: Any) -> bytes:
    """A protocol-shaped observation, moved onto Maze's core, as the adapter hands it out."""
    result = sample()
    result["core"] = {**result["core"], "x": 111, "y": 84}
    result["buildings"] = [
        {"block": "core-shard", "x": 111, "y": 84, "rotation": 0, "health": 1100.0, "team": TEAM}
    ]
    result.update(changes)
    return encode_observation(result)


def test_the_scripted_agent_reads_bytes_and_returns_bytes() -> None:
    agent: Agent = ScriptedAgent()  # mypy checks the fit
    actions = agent.decide(maze_observation(units=[]))
    assert [json.loads(action) for action in actions] == [place(plan) for plan in MAZE.shield]


def test_the_scripted_agent_takes_another_layout() -> None:
    agent = ScriptedAgent(LAYOUT)
    assert agent.layout is LAYOUT
    observation = maze_observation(units=[])
    assert [json.loads(a) for a in agent.decide(observation)] == [
        place(plan) for plan in LAYOUT.shield
    ]


def test_the_scripted_agent_refuses_an_observation_the_protocol_does_not_give() -> None:
    result = sample()
    del result["units"]
    with pytest.raises(envelope.ProtocolError):
        ScriptedAgent().decide(encode_observation(result))


def test_the_idle_agent_sends_nothing() -> None:
    agent: Agent = IdleAgent()
    assert list(agent.decide(maze_observation())) == []


def test_mazes_anchor_is_about_a_builds_reach_from_the_post_on_the_far_side_of_the_shield() -> None:
    post_x, post_y = MAZE.post
    anchor = MAZE.anchor
    # The builder AI holds a builder about 25 tiles from its plan, so the anchor sits that far
    # east of the post, past the shield, along the daggers' way in.
    assert 22 <= math.dist((anchor.x, anchor.y), MAZE.post) <= 26
    assert all(post_x < plan.x < anchor.x for plan in MAZE.shield)
    assert MAZE.tolerance > 0
    assert all(abs(y - post_y) <= 12 for _, y in MAZE.spare)
