---
type: record
status: active
created: 2026-12-11
---

# Place the scripted agent's walls on the line of fire

This is the plan for BW-91, written before the change it names, as the backlog's Decide before measuring rule asks. It holds the cause, the one change, the run that will measure it, and what counts as success or failure. It changes no code.

## Status

Accepted

## Context

The scripted baseline reads `waves_run` 8 on Maze at seed 0 (`steps_per_decision` 600, no step cap reached). BW-91 asks for 9 or more, in a run whose replay matches. A run reaches `waves_run` 9 when wave 9 spawns, which is tick 72,000: the first wave spawns at tick 14,400 and a wave spawns every 7,200 ticks after it. The core must be alive then.

### The run that was read

One run was recorded for this plan with the repo's own test, `test_recorded_run_integration.py`, on one server, at commit `0e9b2d5` with a clean tree (`code.diff` null), so the agent and plugin are the current ones. Its replay matched: `test_a_scripted_run_replays_every_entry` passed. The run folder is `20261211-215241-a40382`, in the git-ignored `runs/` folder, so it is not committed. It reads `waves_run` 8, outcome loss, `core_health` 0, ended at step 65,400 (tick 65,274).

A second pass replayed that run's logged actions at the same ticks on a fresh game, stepping 30 ticks at a time and observing each 30 ticks in two windows (ticks 42,600 to 44,400 and 63,600 to 65,400). Its observations at every 600-tick mark matched the log exactly (0 mismatches), so the finer view is of the same game. It sent nothing the recorded agent did not send.

### What the record shows

- Copper never grew. It went from 200 to 122 by tick 1,200 (three large walls and the anchor wall) and stayed 122 until tick 43,200. After that every copper spent went to rebuilding: 90, 56, 26, and 23 at tick 64,800. 14 of 14 action results were `accepted`, so no action was refused.
- Core health: 1,100 until tick 43,200, then 587 (tick 43,800), 326 (51,600), 254 (58,800), and 0 by tick 65,274. Each drop came right after the top shield wall, the large wall at (114, 86), was destroyed. That wall was destroyed four times: before ticks 43,200, 51,000, 58,800 and 65,100.
- The bottom shield wall, at (114, 82), stood at 1,280 health at every observation of the run. The middle wall, at (114, 84), had taken 521 damage by the end. So about 2,050 health of wall stood where nothing shot, while the top wall died four times.
- The end, in 30-tick steps: four daggers stopped at y 89 and x 116 to 125 and shot at the core. The top wall went from 1,004 health at tick 64,650 to gone at 65,100. With it gone, the core went from 254 at tick 65,100 to 20 at 65,250. The builder killed two daggers in the first 600 ticks of that fight, and two were still at full health at the end.
- The mace and the crawlers of that wave had nothing to do with it. At tick 65,274 the mace was at x 195 and the crawlers at x 169 to 176, a hundred tiles from the core. Wave 8's mace (the only one before wave 11) spawns at tick 64,800 and cannot reach the shield before about tick 71,800.
- Each wave's units reach the shield about 7,000 ticks after they spawn, and the builder kills them one at a time, about one per 300 ticks. The daggers per wave are 1, 1, 2, 2, 3, 3, 4 and 4, so each group's fight is longer and costs more wall than the one before.

### What the game's source shows

All from Mindustry v160.8, the version the pack pins (`MINDUSTRY_VERSION` in `server.py`).

- A dagger has 150 health and a bullet of 9 damage every 13 ticks, at speed 2.5 for 60 ticks, so its range is 150 world units ([`UnitTypes.java`](https://github.com/Anuken/Mindustry/blob/v160.8/core/src/mindustry/content/UnitTypes.java#L100), `dagger`). That is 41.5 damage a second. A world tile is 8 units.
- A ground unit within `range / 1.3 + core size × 4` units of the core, 127 units or about 16 tiles for a dagger, aims at the core. It keeps walking until it is within half its range of the core, 75 units or about 9.4 tiles ([`GroundAI.java`](https://github.com/Anuken/Mindustry/blob/v160.8/core/src/mindustry/ai/types/GroundAI.java#L29), lines 29 to 38). The daggers in the record stopped 7 to 9 tiles from the core, which fits.
- A bullet with `collidesTiles` hits a building of the other team on its way ([`BulletType.java`](https://github.com/Anuken/Mindustry/blob/v160.8/core/src/mindustry/entities/bullet/BulletType.java#L133), line 133, true by default).
- A large copper wall costs 24 copper and has 1,280 health ([`Blocks.java`](https://github.com/Anuken/Mindustry/blob/v160.8/core/src/mindustry/content/Blocks.java#L1714), lines 1708 to 1718): 53 health for each copper. The small wall gives the same per copper.
- The builder is an `alpha` with 150 health, and its bolt does 11 damage every 17 ticks to units and 0 to buildings ([`UnitTypes.java`](https://github.com/Anuken/Mindustry/blob/v160.8/core/src/mindustry/content/UnitTypes.java#L2494), `alpha`). A mace has 550 health and 4 armor, and a crawler's blast does 80 damage, 0.68 to a building (`mace` and `crawler` in the same file).

### The cause

The shield cannot hold because its health is spread over three fixed walls, but the fire lands on one. The daggers stand at y 89 and aim at the core's centre, (111, 84). The straight line from them to the core crosses the shield at y 86 to 87 for the daggers nearest the core, and at y 84 to 85 for the ones farther back. So the top wall takes almost all of it and dies each wave, then the core takes the rest. Core health is not repaired and the map gives no copper, so each lost wall and each hit on the core is permanent. By tick 64,800 the run held 254 core health, 23 copper (one wall costs 24), and about 2,050 health of wall that nothing had shot at. The next group of four daggers did what the three before it did, with nothing left to spend.

## Decision

`ScriptedAgent` places its shield walls on the line of fire, which the agent reads from where the enemy stands. The fixed `shield` tiles of `MAZE` go, and one rule replaces them. Everything else stays: the no-core rule, the anchor wall, the builder's post and the spare conveyor.

At each decision:

1. Take the enemy ground unit nearest the core that is within 20 tiles of the core's centre. A ground unit is a type the pack lists as one (`dagger`, `mace`, `crawler` and the other walkers), so flyers do not count.
2. Take the point 4 tiles from the core's centre along the straight line toward that unit.
3. If a large copper wall of ours does not already cover that point, and the core holds at least 30 copper (24 for the wall, 6 kept for the anchor), place a `copper-wall-large` on the tile that covers it.
4. Place at most one wall a decision. With no such unit, place no wall.

This is a general rule. It uses the observation's unit positions and the core's position and items, and no coordinate of Maze's enemy path. What stays specific to Maze is the layout's anchor, post, tolerance and spare tiles, which hold the builder in range of the walls. Those are untouched, and BW-39 and BW-87 own the map-general version of them.

It addresses the cause directly. Four tiles from the centre, the lines from every place a dagger stops pass within about 1.3 tiles of each other (the lines run at 17 to 32 degrees from the core on Maze), so one large wall covers them, and the 53 health a copper buys sits where the bullets land. The first wall now appears at the first decision where an enemy walker is within 20 tiles, which in the record is tick 21,600, and not at tick 0. That costs some core health to wave 1's single dagger, which the model below counts.

The agent stays a function of the observation alone, so a recorded run still checks its decisions against its logged observations.

### Does it need action results (BW-77)?

No. The rule reads the next observation, as the current agent does: a wall that is not there is placed again at the next decision. All 14 results in the record were accepted. The measuring run's log holds each `act` result, and if the run fails, that is where a refused place would show. BW-77 stays open for what it asks, and this plan does not depend on it.

### Rejected

- **Stop re-placing the anchor.** The anchor wall, in the daggers' path, was destroyed and placed again four times, about 21 copper net. But after each rebuild the builder stood 25 tiles or more from the daggers (x 91 to 101 against x 117 to 125), past its bolt's 18.75-tile reach, and the anchor is what brings it back. Without it the builder stops shooting.
- **More walls on the fixed line.** 23 copper was left at tick 64,800, one wall short. The copper is the limit, and it is also why the walls must go where the fire is.
- **More copper.** Maze has no copper ore, and `ScriptedAgent` cannot get any.
- **Move the builder's post for a faster kill rate.** It might help, and the record cannot say by how much, since the kill rate was read only in two windows. It is a candidate for the next plan if this one misses.

## The expected result

I expect `waves_run` 9, and I expect the margin to be thin. I do not expect 10: wave 8's group, with a mace of 550 health and 4 armor (the builder's bolt does 7 damage to it), reaches the shield near tick 71,800, and wave 9 spawns at 72,000, so surviving it into tick 79,200 needs more wall than 200 copper buys.

The reasoning, with its limits:

- The record absorbed about 6,500 health by tick 65,274: four top walls (5,120), 521 on the middle wall and 846 on the core.
- To stand at tick 72,000, the shield and core must also absorb the rest of wave 7's four daggers (about 1,400) and the first 150 ticks or so of wave 8's fire (about 400), about 1,800 more. The kill rate was read in two windows only, so call it 1,500 to 2,500.
- The rule can buy about 170 copper of wall, about 7 large walls and 8,900 health, after the anchor's 6 and about 24 for its re-placements, plus the core's 1,100. That is about 10,000 against about 8,300 needed. The margin is 10 to 20 percent, with no stranded health assumed, and some wall will be left standing with health in it when the run ends.
- Wave 1's single dagger shoots the core before the first wall is up, which the figures above already allow for at about 200 health.

So 9 is the likely reading and 8 is a real possibility. The measuring run decides it, and the plan says what happens if it is 8.

## Measuring

The plan merges first. The measuring run then starts only after this record's merge time, from the checkout that holds the changed `ScriptedAgent`, with one game server and one run at a time. The baseline run and the probe above read the unchanged agent, so they come before the change and are not the measuring run.

```sh
mise exec -- uv run python -m pytest -m integration games/mindustry/adapter/tests/test_recorded_run_integration.py -k scripted --basetemp=runs/bw91-measure -q
```

It records one run of Maze at seed 0 with `steps_per_decision` 600, and replays it. The name after `--basetemp` must not exist, since pytest empties it. Then read the score:

```sh
mise exec -- uv run python -c "import glob; from pathlib import Path; from bulwark_core.scoring import read_scores; r = read_scores(Path(glob.glob('runs/bw91-measure/scripted0/*')[0])); print(r.outcome, [(s.name, s.value) for s in r.scores])"
```

- **Success:** the `waves_run` score reads 9 or more, and the replay test in the same pytest run passes with `mismatch` None, which is the BW-91 Done when. The run's commit in `run.json` is the one holding the change. If the agent holds on past the test's cap of 120,000 steps and the test fails only on its `done` check, that is a success on `waves_run`, and the run folder is read the same way.
- **Failure:** `waves_run` 8 or fewer. BW-91 stays open and the change is not kept as a gain. The same reading goes into the next plan: core health per wave, which wall fell and when, copper left, and what stood at the end. The next plan starts from the rejected options above, with that data picking between them. The same agent is not run again hoping for a different number.
- **A replay mismatch** is not a score. It is a defect in the bridge to find first, as the 10 of 10 mismatches before the reset fix were.

## Out of scope

Other maps and seeds (BW-87, BW-88), the map grid (BW-39), action results (BW-77), the builder's post and anchor, the observation and the plugin, the metric's settings, any second agent, and anything that changes the scored `waves_run` other than `ScriptedAgent`.

## What is shown and what is inferred

Shown by the record or the game's source: every number in "What the record shows", the daggers' stopping place and the core's loss of health after the top wall fell, and the game facts with the lines cited above.

Inferred, and not separated by the record: that the daggers' bullets hit the top wall because it lies on the line to the core. The 30-tick view fits it, since the core took no damage while that wall stood and took 1.6 health a tick as soon as it fell, but it did not track a bullet. That a wall four tiles from the core covers the lines from every stopping place, which is geometry from the observed positions. The kill rate of one dagger in about 300 ticks, read in two windows. And the whole expected result, which is a model and not a run.

## Consequences

BW-91's change to `ScriptedAgent` can now be written against a named cause and a named measurement. If it succeeds, the notes' dial for `waves_run` moves to the new value in the backlog step. The shield no longer has fixed positions, so the layout's doc comment, its unit tests and `MAZE`'s numbers change with it, in that PR.
