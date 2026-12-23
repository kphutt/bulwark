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
    post=(15.0, 10.0),
    tolerance=3.0,
    spare=((5, 5), (6, 5), (7, 5)),
    wall_cost=24,
    renew_below=640.0,
    quiet_distance=50.0,
    aim_distance=21.4,
)
"""A small layout, so the rules are tested apart from Maze's tiles."""

LAYOUT3 = Layout(
    shield=(
        Plan("copper-wall-large", 20, 10),
        Plan("copper-wall-large", 22, 11),
        Plan("copper-wall-large", 24, 11),
    ),
    post=LAYOUT.post,
    tolerance=LAYOUT.tolerance,
    spare=LAYOUT.spare,
    wall_cost=24,
    renew_below=640.0,
    quiet_distance=50.0,
    aim_distance=21.4,
)
"""Three walls deep, as Maze's shield is, for the rules that read the walls in order."""

SHIELD_UP = [(plan.block, plan.x, plan.y) for plan in LAYOUT.shield]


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
        episode=None,
    )


def place(plan: Plan) -> dict[str, object]:
    return {"type": "place", "block": plan.block, "x": plan.x, "y": plan.y, "rotation": 0}


def conveyor(x: int, y: int) -> dict[str, object]:
    return {"type": "place", "block": "conveyor", "x": x, "y": y, "rotation": 0}


ON_POST = unit(15.0, 10.0)
STRAYED = unit(30.0, 30.0)
SHIELD3_UP = [(plan.block, plan.x, plan.y) for plan in LAYOUT3.shield]


def remove(plan: Plan) -> dict[str, object]:
    return {"type": "remove", "x": plan.x, "y": plan.y}


def enemy_at(distance: float, kind: str = "dagger", team: str = "crux") -> client.Unit:
    """An enemy unit `distance` tiles east of the core's center."""
    return unit(10.0 + distance, 10.0, team=team, kind=kind)


def aim(x: int, y: int) -> dict[str, object]:
    """The conveyor a strayed builder is aimed with: a place of a conveyor at the tile."""
    return conveyor(x, y)


def test_with_no_core_the_agent_sends_nothing() -> None:
    assert decide(LAYOUT, state(core=False)) == []
    assert decide(LAYOUT, state(core=False, units=[ON_POST])) == []
    assert decide(LAYOUT, state(core=False, units=[STRAYED])) == []


def test_the_first_decision_places_the_shield_in_order() -> None:
    assert decide(LAYOUT, state()) == [place(plan) for plan in LAYOUT.shield]


def test_only_the_missing_shield_walls_are_placed() -> None:
    assert decide(LAYOUT, state(SHIELD_UP[:1], [ON_POST])) == [place(LAYOUT.shield[1])]


def test_a_shield_wall_still_a_construction_site_is_placed_again() -> None:
    built = [("build2", 20, 10), SHIELD_UP[1]]
    assert decide(LAYOUT, state(built, [ON_POST])) == [place(LAYOUT.shield[0])]


def test_another_teams_building_on_a_shield_tile_does_not_count() -> None:
    others = [building("copper-wall-large", 20, 10, team="crux")]
    assert decide(LAYOUT, state(SHIELD_UP[1:], [ON_POST], others=others)) == [
        place(LAYOUT.shield[0])
    ]


def test_with_everything_up_and_the_builder_on_its_post_the_agent_waits() -> None:
    assert decide(LAYOUT, state(SHIELD_UP, [ON_POST])) == []


def test_shield_work_comes_before_aiming_a_strayed_builder() -> None:
    assert decide(LAYOUT, state(SHIELD_UP[1:], [STRAYED])) == [place(LAYOUT.shield[0])]
    worn = {(20, 10): 100.0}
    assert decide(LAYOUT, state(SHIELD_UP, [STRAYED], worn=worn)) == [remove(LAYOUT.shield[0])]


@pytest.mark.parametrize(
    ("x", "y"),
    [
        (17.99, 10.0),
        (18.0, 10.0),
        (15.0, 7.0),
        (12.0, 10.0),
        (15.0 + 3 / math.sqrt(2), 10.0 + 3 / math.sqrt(2)),
        (15.0, 10.0),
    ],
)
def test_a_builder_within_the_tolerance_of_its_post_gets_nothing(x: float, y: float) -> None:
    assert decide(LAYOUT, state(SHIELD_UP, [unit(x, y)])) == []


@pytest.mark.parametrize(
    ("x", "y", "tile"),
    [
        (18.01, 10.0, (-6, 10)),
        (15.0, 13.01, (15, -11)),
        (10.0, 20.0, (25, -9)),
        (30.0, 30.0, (2, -7)),
    ],
)
def test_a_builder_outside_the_tolerance_is_aimed_at_a_tile_beyond_its_post(
    x: float, y: float, tile: tuple[int, int]
) -> None:
    assert decide(LAYOUT, state(SHIELD_UP, [unit(x, y)])) == [aim(*tile)]


@pytest.mark.parametrize(
    ("x", "y", "tile"),
    [
        (106.8, 77.3, (107, 110)),  # where the first plan's builder rested
        (95.1, 74.3, (120, 106)),
        (95.5, 74.4, (120, 106)),
        (111.0, 89.0, (86, 89)),  # 85.6 rounds up
        (103.0, 89.0, (128, 89)),  # 128.4 rounds down
        (107.0, 93.0, (107, 68)),  # 67.6 rounds up
        (107.0, 85.0, (107, 110)),  # 110.4 rounds down
        (89.8, 92.9, (128, 84)),
        (120.0, 100.0, (91, 75)),
    ],
)
def test_the_aimed_tile_is_21_tiles_beyond_the_post_on_the_line_from_the_builder(
    x: float, y: float, tile: tuple[int, int]
) -> None:
    observation = state(
        [(p.block, p.x, p.y) for p in MAZE.shield], [unit(x, y)], core=True, copper=100
    )
    assert decide(MAZE, observation) == [aim(*tile)]


def test_the_aim_distance_is_the_layouts() -> None:
    layout = replace(LAYOUT, aim_distance=10.0)
    assert decide(layout, state(SHIELD_UP, [unit(30.0, 10.0)])) == [aim(5, 10)]


def test_a_conveyor_already_on_the_aimed_tile_is_removed_instead() -> None:
    standing = [*SHIELD_UP, ("conveyor", -6, 10)]
    assert decide(LAYOUT, state(standing, [unit(18.01, 10.0)])) == [
        {"type": "remove", "x": -6, "y": 10}
    ]


def test_removing_the_conveyor_on_the_aimed_tile_costs_nothing_so_it_needs_no_copper() -> None:
    standing = [*SHIELD_UP, ("conveyor", -6, 10)]
    observation = state(standing, [unit(18.01, 10.0)], copper=0)
    assert decide(LAYOUT, observation) == [{"type": "remove", "x": -6, "y": 10}]


def test_a_conveyor_on_another_tile_does_not_stop_the_aim() -> None:
    standing = [*SHIELD_UP, ("conveyor", -5, 10), ("conveyor", -6, 11)]
    assert decide(LAYOUT, state(standing, [unit(18.01, 10.0)])) == [aim(-6, 10)]


def test_another_block_or_another_teams_conveyor_on_the_aimed_tile_is_not_ours_to_remove() -> None:
    wall = [*SHIELD_UP, ("copper-wall", -6, 10)]
    assert decide(LAYOUT, state(wall, [unit(18.01, 10.0)])) == [aim(-6, 10)]
    others = [building("conveyor", -6, 10, team="crux")]
    assert decide(LAYOUT, state(SHIELD_UP, [unit(18.01, 10.0)], others=others)) == [aim(-6, 10)]


@pytest.mark.parametrize(("copper", "expected"), [(0, []), (1, [aim(-6, 10)]), (2, [aim(-6, 10)])])
def test_the_aim_is_placed_only_with_the_conveyors_one_copper(
    copper: int, expected: list[dict[str, object]]
) -> None:
    assert decide(LAYOUT, state(SHIELD_UP, [unit(18.01, 10.0)], copper=copper)) == expected


def test_only_the_agents_own_unit_counts_as_the_builder() -> None:
    enemy = unit(15.0, 10.0, team="crux", kind="dagger")
    # With only an enemy on the post, there is no builder, so the agent makes one.
    assert decide(LAYOUT, state(SHIELD_UP, [enemy])) == [conveyor(5, 5)]
    # The builder is found among the enemies, wherever it is listed.
    assert decide(LAYOUT, state(SHIELD_UP, [enemy, ON_POST])) == []


def test_with_no_builder_the_shield_walls_make_one() -> None:
    assert decide(LAYOUT, state()) == [place(plan) for plan in LAYOUT.shield]


def test_with_no_builder_and_the_shield_up_a_conveyor_makes_one_on_the_first_free_spare_tile() -> (
    None
):
    assert decide(LAYOUT, state(SHIELD_UP)) == [conveyor(5, 5)]
    used = [("conveyor", 5, 5)]
    assert decide(LAYOUT, state(SHIELD_UP + used)) == [conveyor(6, 5)]
    used = [("conveyor", 5, 5), ("conveyor", 6, 5)]
    assert decide(LAYOUT, state(SHIELD_UP + used)) == [conveyor(7, 5)]


@pytest.mark.parametrize("team", ["crux", "derelict"])
def test_a_spare_tile_another_teams_building_is_listed_at_is_taken(team: str) -> None:
    others = [building("copper-wall", 5, 5, team=team)]
    assert decide(LAYOUT, state(SHIELD_UP, others=others)) == [conveyor(6, 5)]


def test_a_spare_tile_covered_by_a_larger_block_listed_elsewhere_still_looks_free() -> None:
    # The documented limit: a 2 by 2 wall at (4, 4) covers (5, 5), but the observation lists it
    # only at (4, 4) and gives no size, so the agent cannot tell. A layout keeps spares clear.
    built = [*SHIELD_UP, ("copper-wall-large", 4, 4)]
    assert decide(LAYOUT, state(built)) == [conveyor(5, 5)]


def test_with_no_builder_and_every_spare_tile_used_the_agent_sends_nothing() -> None:
    used = [("conveyor", x, y) for x, y in LAYOUT.spare]
    assert decide(LAYOUT, state(SHIELD_UP + used)) == []


@pytest.mark.parametrize(
    ("copper", "expected"), [(0, []), (1, [conveyor(5, 5)]), (200, [conveyor(5, 5)])]
)
def test_with_no_builder_the_conveyor_needs_its_one_copper(
    copper: int, expected: list[dict[str, object]]
) -> None:
    assert decide(LAYOUT, state(SHIELD_UP, copper=copper)) == expected


def test_every_action_the_agent_sends_is_one_the_adapter_reads() -> None:
    worn = {(20, 10): 1.0}
    observations = [
        state(),
        state(SHIELD_UP),
        state(SHIELD_UP, [STRAYED]),
        state(SHIELD_UP[1:], [STRAYED]),
        state(SHIELD_UP, [STRAYED], worn=worn),
        state([*SHIELD_UP, ("conveyor", 2, -7)], [STRAYED]),
    ]
    sent = 0
    for observation in observations:
        for action in decide(LAYOUT, observation):
            data = encode_action(action)
            assert data == json.dumps(action, separators=(",", ":")).encode("utf-8")
            command = decode_action(data)
            assert isinstance(command, Command)
            assert command.method == action["type"]
            sent += 1
    assert sent == 7


def maze_observation(**changes: Any) -> bytes:
    """A protocol-shaped observation, moved onto Maze's core, as the adapter hands out."""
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


def test_the_scripted_agent_says_what_it_could_not_read() -> None:
    with pytest.raises(envelope.ProtocolError, match=r"^the observation is not valid UTF-8"):
        ScriptedAgent().decide(b"\xff")


def test_the_idle_agent_sends_nothing() -> None:
    agent: Agent = IdleAgent()
    assert list(agent.decide(maze_observation())) == []


def test_mazes_aim_distance_is_a_little_under_a_builds_reach_and_its_spares_are_near_the_post() -> (
    None
):
    # The builder AI holds a builder about 25.5 tiles from its plan, and a conveyor is built as
    # soon as it is in reach, so the aim lands a little nearer than that.
    assert 20 <= MAZE.aim_distance < 25.5
    assert MAZE.tolerance > 0
    assert all(abs(y - MAZE.post[1]) <= 12 for _, y in MAZE.spare)


QUIET = SHIELD_UP


@pytest.mark.parametrize(
    ("distance", "quiet"),
    [(0.0, False), (49.99, False), (50.0, False), (50.01, True), (200.0, True)],
)
def test_an_enemy_within_50_tiles_of_the_core_stops_the_shield_work(
    distance: float, quiet: bool
) -> None:
    observation = state(SHIELD_UP[1:], [ON_POST, enemy_at(distance)])
    assert decide(LAYOUT, observation) == ([place(LAYOUT.shield[0])] if quiet else [])


def test_the_distance_is_measured_from_the_cores_center_in_both_axes() -> None:
    near = unit(10.0 + 35.0, 10.0 + 35.0, team="crux", kind="dagger")  # 49.5 tiles away
    far = unit(10.0 + 36.0, 10.0 + 36.0, team="crux", kind="dagger")  # 50.9 tiles away
    assert decide(LAYOUT, state(SHIELD_UP[1:], [ON_POST, near])) == []
    assert decide(LAYOUT, state(SHIELD_UP[1:], [ON_POST, far])) == [place(LAYOUT.shield[0])]


@pytest.mark.parametrize("team", ["crux", "derelict"])
@pytest.mark.parametrize("kind", ["dagger", "flare", "crawler"])
def test_any_enemy_unit_counts_whatever_its_type(team: str, kind: str) -> None:
    observation = state(SHIELD_UP[1:], [ON_POST, enemy_at(30.0, kind, team)])
    assert decide(LAYOUT, observation) == []


def test_the_agents_own_units_never_stop_the_shield_work() -> None:
    nearby = [ON_POST, unit(10.0, 10.0)]
    assert decide(LAYOUT, state(SHIELD_UP[1:], nearby)) == [place(LAYOUT.shield[0])]


def test_with_an_enemy_near_no_shield_action_is_sent_but_the_builder_is_still_aimed() -> None:
    observation = state(SHIELD_UP[1:], [STRAYED, enemy_at(40.0)])
    assert decide(LAYOUT, observation) == [aim(2, -7)]


def test_with_an_enemy_near_a_worn_wall_is_left_and_the_builder_is_still_aimed() -> None:
    worn = {(20, 10): 1.0}
    assert decide(LAYOUT, state(SHIELD_UP, [ON_POST, enemy_at(40.0)], worn=worn)) == []
    observation = state(SHIELD_UP, [STRAYED, enemy_at(40.0)], worn=worn)
    assert decide(LAYOUT, observation) == [aim(2, -7)]


def test_with_an_enemy_near_and_no_builder_the_conveyor_is_still_placed_before_any_wall() -> None:
    observation = state(SHIELD_UP[1:], [enemy_at(30.0)], copper=100)
    assert decide(LAYOUT, observation) == [conveyor(5, 5)]


def test_with_an_enemy_near_a_conveyor_on_the_aimed_tile_is_still_removed() -> None:
    standing = [*SHIELD_UP, ("conveyor", 2, -7)]
    observation = state(standing, [STRAYED, enemy_at(40.0)], copper=0)
    assert decide(LAYOUT, observation) == [{"type": "remove", "x": 2, "y": -7}]


@pytest.mark.parametrize(
    ("copper", "placed"),
    [(0, False), (24, False), (25, True), (26, True), (200, True)],
)
def test_one_missing_wall_is_placed_only_with_its_cost_and_one_copper_in_hand(
    copper: int, placed: bool
) -> None:
    expected = [place(LAYOUT.shield[0])] if placed else []
    assert decide(LAYOUT, state(SHIELD_UP[1:], [ON_POST], copper=copper)) == expected


@pytest.mark.parametrize(
    ("copper", "count"),
    [(24, 0), (25, 1), (48, 1), (49, 2), (200, 2)],
)
def test_several_missing_walls_are_placed_innermost_first_while_the_copper_lasts(
    copper: int, count: int
) -> None:
    observation = state(None, [ON_POST], copper=copper)
    assert decide(LAYOUT, observation) == [place(plan) for plan in LAYOUT.shield[:count]]


@pytest.mark.parametrize(
    ("copper", "count"), [(24, 0), (25, 1), (48, 1), (49, 2), (72, 2), (73, 3)]
)
def test_three_missing_walls_add_up_each_taking_24_off_what_the_next_must_clear(
    copper: int, count: int
) -> None:
    observation = state(None, [ON_POST], copper=copper)
    assert decide(LAYOUT3, observation) == [place(plan) for plan in LAYOUT3.shield[:count]]


def test_a_wall_that_cannot_be_paid_for_leaves_the_walls_after_it_unplaced() -> None:
    observation = state(None, [ON_POST], copper=48)
    assert decide(LAYOUT3, observation) == [place(LAYOUT3.shield[0])]


def test_with_unpaid_walls_the_agent_goes_on_to_aim_the_builder_and_never_buys_a_wall_for_it() -> (
    None
):
    observation = state(None, [STRAYED], copper=24)
    assert decide(LAYOUT, observation) == [aim(2, -7)]


@pytest.mark.parametrize(("copper", "removed"), [(0, False), (12, False), (13, True), (14, True)])
def test_a_worn_wall_is_removed_only_with_its_net_cost_and_one_copper_in_hand(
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
    [(12, 0), (13, 1), (24, 1), (25, 2), (36, 2), (37, 3), (200, 3)],
)
def test_removals_add_up_each_taking_12_copper_off_what_the_next_must_clear(
    copper: int, count: int
) -> None:
    worn = {(plan.x, plan.y): 10.0 for plan in LAYOUT3.shield}
    observation = state(SHIELD3_UP, [ON_POST], copper=copper, worn=worn)
    assert decide(LAYOUT3, observation) == [remove(plan) for plan in LAYOUT3.shield[:count]]


def test_removal_goes_innermost_first_and_skips_walls_that_are_not_worn() -> None:
    worn = {(22, 11): 10.0, (24, 11): 10.0}
    observation = state(SHIELD3_UP, [ON_POST], copper=13, worn=worn)
    assert decide(LAYOUT3, observation) == [remove(LAYOUT3.shield[1])]


def test_a_wall_is_placed_and_a_worn_one_removed_in_one_decision_when_both_are_paid_for() -> None:
    built = SHIELD_UP[1:]
    observation = state(built, [ON_POST], copper=37, worn={(20, 12): 5.0})
    assert decide(LAYOUT, observation) == [place(LAYOUT.shield[0]), remove(LAYOUT.shield[1])]
    # One copper short of 24 for the place, 12 net and 1 more, and the removal waits.
    observation = state(built, [ON_POST], copper=36, worn={(20, 12): 5.0})
    assert decide(LAYOUT, observation) == [place(LAYOUT.shield[0])]


def test_no_wall_is_removed_while_a_missing_one_is_unpaid() -> None:
    observation = state(SHIELD3_UP[2:], [ON_POST], copper=48, worn={(24, 11): 5.0})
    assert decide(LAYOUT3, observation) == [place(LAYOUT3.shield[0])]


def test_a_wall_still_a_construction_site_is_placed_not_removed() -> None:
    built = [("build2", 20, 10), SHIELD_UP[1]]
    observation = state(built, [ON_POST], worn={(20, 10): 10.0})
    assert decide(LAYOUT, observation) == [place(LAYOUT.shield[0])]


def test_another_teams_worn_wall_on_a_shield_tile_is_not_ours_to_remove() -> None:
    others = [building("copper-wall-large", 20, 10, team="crux", health=1.0)]
    assert decide(LAYOUT, state(SHIELD_UP[1:], [ON_POST], others=others)) == [
        place(LAYOUT.shield[0])
    ]


def test_a_quiet_decision_with_nothing_due_sends_nothing() -> None:
    assert decide(LAYOUT, state(QUIET, [ON_POST], copper=0)) == []
    assert decide(LAYOUT, state(QUIET, [ON_POST, enemy_at(80.0)], copper=12)) == []


@pytest.mark.parametrize("sent", ["place", "remove"])
def test_when_the_shield_work_sent_something_the_aim_sends_nothing(sent: str) -> None:
    if sent == "place":
        observation = state(SHIELD_UP[1:], [STRAYED])
        expected = [place(LAYOUT.shield[0])]
    else:
        observation = state(SHIELD_UP, [STRAYED], worn={(20, 12): 5.0})
        expected = [remove(LAYOUT.shield[1])]
    assert decide(LAYOUT, observation) == expected


def test_the_agent_acts_on_each_observation_alone() -> None:
    observation = state(QUIET, [ON_POST], copper=100, worn={(20, 10): 1.0})
    assert decide(LAYOUT, observation) == decide(LAYOUT, observation)


def test_mazes_shield_is_three_walls_stacked_on_the_line_of_fire() -> None:
    assert [(p.block, p.x, p.y) for p in MAZE.shield] == [
        ("copper-wall-large", 113, 85),
        ("copper-wall-large", 115, 86),
        ("copper-wall-large", 117, 86),
    ]
    assert (MAZE.wall_cost, MAZE.renew_below, MAZE.quiet_distance, MAZE.aim_distance) == (
        24,
        640.0,
        50.0,
        21.4,
    )
    # Each wall covers its tile and the next one right and up; none may overlap another, the core
    # (110 to 112, 83 to 85) or a spare tile.
    covered = [{(p.x + dx, p.y + dy) for dx in (0, 1) for dy in (0, 1)} for p in MAZE.shield]
    core = {(x, y) for x in range(110, 113) for y in range(83, 86)}
    everything = [*covered, core, set(MAZE.spare)]
    for i, first in enumerate(everything):
        for second in everything[i + 1 :]:
            assert first.isdisjoint(second)


def test_the_plans_action_table_on_maze() -> None:
    """Decisions from the model run behind decision 0009's action table, as observations."""
    walls = [(p.block, p.x, p.y) for p in MAZE.shield]
    w1, w2, w3 = MAZE.shield

    def observe(
        built: list[tuple[str, int, int]],
        builder: tuple[float, float] | None,
        copper: int,
        worn: dict[tuple[int, int], float] | None = None,
    ) -> client.Observation:
        own = [building(b, x, y, health=(worn or {}).get((x, y), 1280.0)) for b, x, y in built]
        own.append(building("core-shard", 111, 84))
        return client.Observation(
            tick=0,
            team=TEAM,
            wave=client.Wave(number=1, countdown_ticks=100, counting=True, coming=()),
            core=client.Core("core-shard", 111, 84, 1100.0, {"copper": copper}),
            buildings=tuple(own),
            units=(unit(*builder),) if builder else (),
            episode=None,
        )

    # Tick 0: nothing stands, so all three walls are placed, innermost first.
    assert decide(MAZE, observe([], None, 200)) == [place(w1), place(w2), place(w3)]
    # Tick 600: the walls are up, 128 copper is left, and the builder rests off its post.
    assert decide(MAZE, observe(walls, (95.1, 74.4), 128)) == [aim(121, 106)]
    aimed = [*walls, ("conveyor", 121, 106)]
    # Tick 36,600: the outer wall is worn to 546, so it is removed, and the middle one stays.
    worn = {(115, 86): 705.0, (117, 86): 546.0}
    assert decide(MAZE, observe(aimed, (107.4, 89.5), 127, worn)) == [remove(w3)]
    # Tick 37,200: it is gone, so it is placed again.
    assert decide(MAZE, observe([*walls[:2], aimed[3]], (93.0, 93.7), 139)) == [place(w3)]
    # Tick 37,800: the builder is off its post, so a conveyor is aimed.
    assert decide(MAZE, observe(aimed, (93.0, 93.7), 115)) == [aim(127, 82)]
    # Tick 58,800: the outer wall fell and the middle one is worn: place one, renew the other.
    fallen = [*walls[:2], ("conveyor", 127, 82), ("conveyor", 128, 85)]
    assert decide(MAZE, observe(fallen, (107.0, 89.2), 75, {(115, 86): 172.0})) == [
        place(w3),
        remove(w2),
    ]
    # Tick 60,000: a conveyor already on the aimed tile is removed.
    standing = [*walls, ("conveyor", 128, 83)]
    assert decide(MAZE, observe(standing, (90.9, 93.3), 39)) == [
        {"type": "remove", "x": 128, "y": 83}
    ]
    # Tick 66,000: 27 copper renews both worn walls, 12 each, and 3 is left.
    worn = {(115, 86): 342.0, (117, 86): 3.0}
    assert decide(MAZE, observe(walls, (107.0, 89.2), 27, worn)) == [remove(w2), remove(w3)]
    # With no builder and 2 copper, only the conveyor is within reach, and with none, nothing is.
    spare = {"type": "place", "block": "conveyor", "x": 100, "y": 80, "rotation": 0}
    assert decide(MAZE, observe(walls, None, 2)) == [spare]
    assert decide(MAZE, observe(walls, None, 0)) == []


def test_a_core_with_no_copper_listed_has_none() -> None:
    observation = state(QUIET)
    assert observation.core is not None
    empty = replace(observation.core, items={})
    assert decide(LAYOUT, replace(observation, core=empty)) == []
