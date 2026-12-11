"""Unit tests for the scripted Mindustry agents. None of them starts a server."""

import json
import math
from dataclasses import replace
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
    wall_cost=24,
    renew_below=640.0,
    anchor_cost=6,
    quiet_distance=50.0,
)
"""A small layout, so the rules are tested apart from Maze's tiles."""

LAYOUT3 = Layout(
    shield=(
        Plan("copper-wall-large", 20, 10),
        Plan("copper-wall-large", 22, 11),
        Plan("copper-wall-large", 24, 11),
    ),
    anchor=LAYOUT.anchor,
    post=LAYOUT.post,
    tolerance=LAYOUT.tolerance,
    spare=LAYOUT.spare,
    wall_cost=24,
    renew_below=640.0,
    anchor_cost=6,
    quiet_distance=50.0,
)
"""Three walls deep, as Maze's shield is, for the rules that read the walls in order."""

SHIELD_UP = [(plan.block, plan.x, plan.y) for plan in LAYOUT.shield]
ANCHOR_UP = [("copper-wall", 40, 10)]


def building(
    block: str, x: int, y: int, team: str = TEAM, health: float = 1280.0
) -> client.Building:
    return client.Building(block=block, x=x, y=y, rotation=0, health=health, team=team)


def unit(x: float, y: float, team: str = TEAM, kind: str = "alpha") -> client.Unit:
    return client.Unit(type=kind, x=x, y=y, health=150.0, team=team)


def state(
    built: list[tuple[str, int, int]] | None = None,
    units: list[client.Unit] | None = None,
    *,
    core: bool = True,
    others: list[client.Building] | None = None,
    copper: int = 200,
    worn: dict[tuple[int, int], float] | None = None,
) -> client.Observation:
    """An observation with the core at (10, 10), the given own buildings and the given units.

    Own buildings have full health, 1,280, unless `worn` gives their tile another."""
    buildings = [
        building(block, x, y, health=(worn or {}).get((x, y), 1280.0))
        for block, x, y in built or []
    ]
    buildings += others or []
    the_core = None
    if core:
        the_core = client.Core("core-shard", 10, 10, 1100.0, {"copper": copper})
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
STRAYED = unit(30.0, 30.0)
SHIELD3_UP = [(plan.block, plan.x, plan.y) for plan in LAYOUT3.shield]


def remove(plan: Plan) -> dict[str, object]:
    return {"type": "remove", "x": plan.x, "y": plan.y}


def enemy_at(distance: float, kind: str = "dagger", team: str = "crux") -> client.Unit:
    """An enemy unit `distance` tiles east of the core's center."""
    return unit(10.0 + distance, 10.0, team=team, kind=kind)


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


QUIET = SHIELD_UP + ANCHOR_UP


@pytest.mark.parametrize(
    ("distance", "quiet"),
    [(0.0, False), (49.99, False), (50.0, False), (50.01, True), (200.0, True)],
)
def test_an_enemy_within_50_tiles_of_the_core_stops_the_shield_work(
    distance: float, quiet: bool
) -> None:
    built = [SHIELD_UP[1], *ANCHOR_UP]
    observation = state(built, [ON_POST, enemy_at(distance)])
    assert decide(LAYOUT, observation) == ([place(LAYOUT.shield[0])] if quiet else [])


def test_the_distance_is_measured_from_the_cores_center_in_both_axes() -> None:
    built = [SHIELD_UP[1], *ANCHOR_UP]
    near = unit(10.0 + 35.0, 10.0 + 35.0, team="crux", kind="dagger")  # 49.5 tiles away
    far = unit(10.0 + 36.0, 10.0 + 36.0, team="crux", kind="dagger")  # 50.9 tiles away
    assert decide(LAYOUT, state(built, [ON_POST, near])) == []
    assert decide(LAYOUT, state(built, [ON_POST, far])) == [place(LAYOUT.shield[0])]


@pytest.mark.parametrize("team", ["crux", "derelict"])
@pytest.mark.parametrize("kind", ["dagger", "flare", "crawler"])
def test_any_enemy_unit_counts_whatever_its_type(team: str, kind: str) -> None:
    built = [SHIELD_UP[1], *ANCHOR_UP]
    assert decide(LAYOUT, state(built, [ON_POST, enemy_at(30.0, kind, team)])) == []


def test_the_agents_own_units_never_stop_the_shield_work() -> None:
    built = [SHIELD_UP[1], *ANCHOR_UP]
    nearby = [ON_POST, unit(10.0, 10.0)]
    assert decide(LAYOUT, state(built, nearby)) == [place(LAYOUT.shield[0])]


def test_a_missing_wall_is_not_placed_in_a_fight_but_the_builder_is_still_moved() -> None:
    built = [SHIELD_UP[1], *ANCHOR_UP]
    observation = state(built, [STRAYED, enemy_at(40.0)])
    assert decide(LAYOUT, observation) == [REMOVE_ANCHOR]


def test_a_worn_wall_is_not_removed_in_a_fight() -> None:
    observation = state(QUIET, [ON_POST, enemy_at(40.0)], worn={(20, 10): 1.0})
    assert decide(LAYOUT, observation) == []


@pytest.mark.parametrize(
    ("copper", "placed"),
    [(0, False), (29, False), (30, True), (31, True), (200, True)],
)
def test_one_missing_wall_is_placed_only_with_its_cost_and_the_anchors_in_hand(
    copper: int, placed: bool
) -> None:
    built = [SHIELD_UP[1], *ANCHOR_UP]
    expected = [place(LAYOUT.shield[0])] if placed else []
    assert decide(LAYOUT, state(built, [ON_POST], copper=copper)) == expected


@pytest.mark.parametrize(
    ("copper", "count"),
    [(29, 0), (30, 1), (53, 1), (54, 2), (200, 2)],
)
def test_several_missing_walls_are_placed_innermost_first_while_the_copper_lasts(
    copper: int, count: int
) -> None:
    observation = state(ANCHOR_UP, [ON_POST], copper=copper)
    assert decide(LAYOUT, observation) == [place(plan) for plan in LAYOUT.shield[:count]]


def test_a_wall_that_cannot_be_paid_for_leaves_the_walls_after_it_unplaced() -> None:
    observation = state(ANCHOR_UP, [ON_POST], copper=53)
    assert decide(LAYOUT3, observation) == [place(LAYOUT3.shield[0])]


def test_with_unpaid_walls_the_agent_goes_on_to_move_the_builder_and_never_buys_a_wall_for_it() -> (
    None
):
    observation = state(QUIET[1:], [STRAYED], copper=29)
    assert decide(LAYOUT, observation) == [REMOVE_ANCHOR]


@pytest.mark.parametrize(("copper", "removed"), [(0, False), (17, False), (18, True), (19, True)])
def test_a_worn_wall_is_removed_only_with_its_net_cost_and_the_anchors_in_hand(
    copper: int, removed: bool
) -> None:
    observation = state(QUIET, [ON_POST], copper=copper, worn={(20, 10): 100.0})
    assert decide(LAYOUT, observation) == ([remove(LAYOUT.shield[0])] if removed else [])


@pytest.mark.parametrize(
    ("health", "removed"), [(639.0, True), (639.99, True), (640.0, False), (1280.0, False)]
)
def test_a_wall_is_worn_below_640_health(health: float, removed: bool) -> None:
    observation = state(QUIET, [ON_POST], worn={(20, 10): health})
    assert decide(LAYOUT, observation) == ([remove(LAYOUT.shield[0])] if removed else [])


@pytest.mark.parametrize(
    ("copper", "count"),
    [(17, 0), (18, 1), (29, 1), (30, 2), (41, 2), (42, 3), (200, 3)],
)
def test_removals_add_up_each_taking_12_copper_off_what_the_next_must_clear(
    copper: int, count: int
) -> None:
    built = [*SHIELD3_UP, *ANCHOR_UP]
    worn = {(plan.x, plan.y): 10.0 for plan in LAYOUT3.shield}
    observation = state(built, [ON_POST], copper=copper, worn=worn)
    assert decide(LAYOUT3, observation) == [remove(plan) for plan in LAYOUT3.shield[:count]]


def test_removal_goes_innermost_first_and_skips_walls_that_are_not_worn() -> None:
    built = [*SHIELD3_UP, *ANCHOR_UP]
    worn = {(22, 11): 10.0, (24, 11): 10.0}
    observation = state(built, [ON_POST], copper=18, worn=worn)
    assert decide(LAYOUT3, observation) == [remove(LAYOUT3.shield[1])]


def test_a_wall_is_placed_and_a_worn_one_removed_in_one_decision_when_both_are_paid_for() -> None:
    built = [SHIELD_UP[1], *ANCHOR_UP]
    observation = state(built, [ON_POST], copper=42, worn={(20, 12): 5.0})
    assert decide(LAYOUT, observation) == [place(LAYOUT.shield[0]), remove(LAYOUT.shield[1])]
    # One copper short of 24 for the place, 12 net and 6 for the anchor, and the removal waits.
    observation = state(built, [ON_POST], copper=41, worn={(20, 12): 5.0})
    assert decide(LAYOUT, observation) == [place(LAYOUT.shield[0])]


def test_no_wall_is_removed_while_a_missing_one_is_unpaid() -> None:
    built = [SHIELD3_UP[2], *ANCHOR_UP]
    observation = state(built, [ON_POST], copper=53, worn={(24, 11): 5.0})
    assert decide(LAYOUT3, observation) == [place(LAYOUT3.shield[0])]


def test_a_wall_still_a_construction_site_is_placed_not_removed() -> None:
    built = [("build2", 20, 10), SHIELD_UP[1], *ANCHOR_UP]
    observation = state(built, [ON_POST], worn={(20, 10): 10.0})
    assert decide(LAYOUT, observation) == [place(LAYOUT.shield[0])]


def test_another_teams_worn_wall_on_a_shield_tile_is_not_ours_to_remove() -> None:
    others = [building("copper-wall-large", 20, 10, team="crux", health=1.0)]
    built = [SHIELD_UP[1], *ANCHOR_UP]
    assert decide(LAYOUT, state(built, [ON_POST], others=others)) == [place(LAYOUT.shield[0])]


def test_a_quiet_decision_with_nothing_due_sends_nothing() -> None:
    assert decide(LAYOUT, state(QUIET, [ON_POST], copper=0)) == []
    assert decide(LAYOUT, state(QUIET, [ON_POST, enemy_at(80.0)], copper=17)) == []


@pytest.mark.parametrize(
    ("copper", "expected"),
    [(0, []), (1, [conveyor(5, 5)]), (5, [conveyor(5, 5)]), (6, [place(LAYOUT.anchor)])],
)
def test_with_no_builder_and_the_anchor_down_the_spare_conveyor_stands_in_below_its_cost(
    copper: int, expected: list[dict[str, object]]
) -> None:
    assert decide(LAYOUT, state(SHIELD_UP, [enemy_at(40.0)], copper=copper)) == expected


@pytest.mark.parametrize(
    ("copper", "expected"), [(0, []), (1, [conveyor(5, 5)]), (200, [conveyor(5, 5)])]
)
def test_with_no_builder_and_the_anchor_up_the_conveyor_needs_its_one_copper(
    copper: int, expected: list[dict[str, object]]
) -> None:
    assert decide(LAYOUT, state(QUIET, copper=copper)) == expected


@pytest.mark.parametrize(
    ("copper", "expected"),
    [(0, []), (5, []), (6, [place(LAYOUT.anchor)]), (7, [place(LAYOUT.anchor)])],
)
def test_a_strayed_builder_gets_a_missing_anchor_only_with_copper_for_it(
    copper: int, expected: list[dict[str, object]]
) -> None:
    assert decide(LAYOUT, state(SHIELD_UP, [STRAYED], copper=copper)) == expected


@pytest.mark.parametrize("copper", [0, 1, 5, 6])
def test_a_strayed_builder_has_a_standing_anchor_removed_whatever_the_copper(copper: int) -> None:
    assert decide(LAYOUT, state(QUIET, [STRAYED], copper=copper)) == [REMOVE_ANCHOR]


def test_in_a_fight_with_no_builder_the_anchor_comes_before_any_wall() -> None:
    observation = state([SHIELD_UP[1]], [enemy_at(30.0)], copper=100)
    assert decide(LAYOUT, observation) == [place(LAYOUT.anchor)]


def test_the_agent_acts_on_each_observation_alone() -> None:
    observation = state(QUIET, [ON_POST], copper=100, worn={(20, 10): 1.0})
    assert decide(LAYOUT, observation) == decide(LAYOUT, observation)


def test_mazes_shield_is_three_walls_stacked_on_the_line_of_fire() -> None:
    assert [(p.block, p.x, p.y) for p in MAZE.shield] == [
        ("copper-wall-large", 113, 85),
        ("copper-wall-large", 115, 86),
        ("copper-wall-large", 117, 86),
    ]
    assert (MAZE.wall_cost, MAZE.renew_below, MAZE.anchor_cost, MAZE.quiet_distance) == (
        24,
        640.0,
        6,
        50.0,
    )
    # Each wall covers its tile and the next one right and up; none may overlap another, the core
    # (110 to 112, 83 to 85), the anchor or a spare tile.
    covered = [{(p.x + dx, p.y + dy) for dx in (0, 1) for dy in (0, 1)} for p in MAZE.shield]
    core = {(x, y) for x in range(110, 113) for y in range(83, 86)}
    others = [core, {(MAZE.anchor.x, MAZE.anchor.y)}, set(MAZE.spare)]
    everything = [*covered, *others]
    for i, first in enumerate(everything):
        for second in everything[i + 1 :]:
            assert first.isdisjoint(second)


def test_the_plans_action_table_on_maze() -> None:
    walls = [(p.block, p.x, p.y) for p in MAZE.shield]
    anchor = [("copper-wall", 131, 84)]
    core = client.Core("core-shard", 111, 84, 1100.0, {})

    def observe(
        built: list[tuple[str, int, int]],
        units: list[client.Unit],
        copper: int,
        worn: dict[tuple[int, int], float] | None = None,
    ) -> client.Observation:
        own = [building(b, x, y, health=(worn or {}).get((x, y), 1280.0)) for b, x, y in built]
        own.append(building("core-shard", 111, 84))
        return client.Observation(
            tick=0,
            team=TEAM,
            wave=client.Wave(number=1, countdown_ticks=100, counting=True, coming=()),
            core=client.Core(core.block, core.x, core.y, core.health, {"copper": copper}),
            buildings=tuple(own),
            units=tuple(units),
        )

    post = unit(*MAZE.post)
    away = unit(130.0, 90.0)
    daggers = [unit(150.0, 89.0, team="crux", kind="dagger")]  # 39 tiles from the core
    w1, w2, w3 = MAZE.shield

    # Tick 0: nothing stands, so all three walls are placed, innermost first.
    assert decide(MAZE, observe([], [], 200)) == [place(w1), place(w2), place(w3)]
    # Tick 600: the walls are up, 128 copper is left, and the builder is off its post.
    assert decide(MAZE, observe(walls, [away], 128)) == [place(MAZE.anchor)]
    # Quiet, everything up and the builder on its post: nothing to do.
    assert decide(MAZE, observe(walls + anchor, [post], 122)) == []
    # A quiet decision with the outer two worn: both are removed, the full innermost stays.
    worn = {(115, 86): 300.0, (117, 86): 400.0}
    assert decide(MAZE, observe(walls + anchor, [post], 122, worn)) == [remove(w2), remove(w3)]
    # 600 ticks later the two are gone, their refunds are in, and both are placed.
    assert decide(MAZE, observe([walls[0], *anchor], [post], 146)) == [place(w2), place(w3)]
    # The placing left the builder off its post: the anchor goes, then comes back.
    assert decide(MAZE, observe(walls + anchor, [away], 98)) == [remove(MAZE.anchor)]
    assert decide(MAZE, observe(walls, [post], 98)) == []
    assert decide(MAZE, observe(walls, [away], 98)) == [place(MAZE.anchor)]
    # In a fight, with wall (115, 86) down and 40 copper, nothing is spent on it.
    assert decide(MAZE, observe([walls[0], walls[2], *anchor], [post, *daggers], 40)) == []
    # Last stretch: 32 copper buys the one missing wall, then 8 copper buys the anchor.
    assert decide(MAZE, observe([walls[0], walls[2], *anchor], [post], 32)) == [place(w2)]
    assert decide(MAZE, observe(walls, [away], 8)) == [place(MAZE.anchor)]
    # With 2 copper and no builder, the anchor is out of reach, so the 1-copper conveyor stands in.
    assert decide(MAZE, observe(walls, [], 2)) == [
        {"type": "place", "block": "conveyor", "x": 100, "y": 80, "rotation": 0}
    ]
    # With nothing left, nothing is sent.
    assert decide(MAZE, observe(walls, [], 0)) == []


def test_a_core_with_no_copper_listed_has_none() -> None:
    observation = state(QUIET)
    assert observation.core is not None
    empty = replace(observation, core=replace(observation.core, items={}))
    assert decide(LAYOUT, empty) == []
