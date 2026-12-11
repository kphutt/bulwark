---
type: record
status: active
created: 2026-12-11
---

# Stack the scripted agent's walls on the line of fire and renew worn ones

This is the plan for BW-91, written before the change it names, as the backlog's Decide before measuring rule asks. It changes no code.

## Status

Accepted

## Context

The scripted baseline reads `waves_run` 8 on Maze at seed 0. BW-91 asks for 9, which needs the core alive when wave 9 spawns, at tick 72,000.

One run was recorded with the repo's own test at commit `0e9b2d5`, and its replay matched. A second pass replayed its actions with an observation every 30 ticks around two fights. It matched the run at every shared tick. A large copper wall costs 24 copper and has 1,280 health. The core starts with 200 copper and 1,100 health, and Maze gives no more of either.

- **One wall takes the fire, and nothing stands behind it.** The daggers walk in along y 89 and shoot from x 115.6 to 130.6 at the core's center, (111, 84). Those lines drop at 14 to 47 degrees and cross the wall at (114, 86), with some hitting (114, 84). The wall at (114, 82) was never hit.
- **The core pays for every gap.** The top wall fell in four fights. All the core's lost health, 513, 261, 72 and 254, went while it was down.
- **A wall placed during a fight is wasted.** At tick 43,200 the top wall was gone and the agent placed it again. Copper fell by 2, the builder left its post, and no site shows in any observation up to tick 43,770, when the fight's last dagger was dead. A new site has 10 health ([`ConstructBlock.java`](https://github.com/Anuken/Mindustry/blob/v160.8/core/src/mindustry/world/blocks/ConstructBlock.java#L43)). The wall came up only after the next decision, with the fight over.
- **Worn walls go into the next fight, and copper sits idle.** The top wall entered wave 4's fight with 191 health while 122 copper lay unspent.

**What the game allows.** This is read from Mindustry v160.8, the version the pack pins.

- A damaged wall cannot be repaired by placing the same wall over it: [`Block.canReplace`](https://github.com/Anuken/Mindustry/blob/v160.8/core/src/mindustry/world/Block.java#L795) refuses the same block unless it rotates.
- Removing a block returns half its cost ([`Rules.java`](https://github.com/Anuken/Mindustry/blob/v160.8/core/src/mindustry/game/Rules.java#L121)), and [`deconstruct`](https://github.com/Anuken/Mindustry/blob/v160.8/core/src/mindustry/world/blocks/ConstructBlock.java#L335) does not scale that by health. So a worn large wall gives back 12 copper, and a full one in its place costs 12 net.
- Ground units follow a flow field in which a wall, and a tile beside one, costs more ([`Pathfinder.java`](https://github.com/Anuken/Mindustry/blob/v160.8/core/src/mindustry/ai/Pathfinder.java#L54)). Moving the shield can therefore move the enemy's lane.

## Decision

Keep the shield three walls deep on the line of fire, and spend copper on it between fights. `MAZE.shield` becomes three large walls, innermost first: (113, 85), (115, 86) and (117, 86). At each decision the agent then does this.

1. If any enemy unit is within 50 tiles of the core's center, leave the shield alone and go to step 4.
2. Place each missing shield wall, innermost first, while the copper left is at least 30: 24 for the wall and 6 kept for the anchor. Take 24 off the copper left for each wall placed.
3. If step 2 could pay for every missing wall, remove each shield wall with less than 640 health, innermost first, while the copper left is at least 18. Start from what step 2 left, and take 12 off for each removal: 24 for its new wall, less the 12 it gives back. The next decision finds the wall missing and places it.
4. If steps 2 and 3 sent nothing, do what the agent does today when the builder is gone or off its post, but never send a place the copper cannot pay for. With no builder, the anchor down and less than 6 copper, place the 1-copper spare block instead of the anchor.

The agent stays a function of one observation. 640 is the break-even: the 12 copper a removal returns buys 640 health of new wall. Removing innermost first follows from the lanes below. In the model the order never matters with 200 copper, and with 170 to 194 it does not change how many mixes pass. A script tried steps 1 to 4 on every copper amount from 0 to 200, with each wall missing, worn or full, and every state of the enemy, the anchor, the builder and the spare tiles. They never ask for more than the copper can pay for, and they place a removed wall at the next decision if the core is still quiet.

- **The one gap left, on purpose.** If an enemy comes within 50 tiles before that next decision, step 4 can spend the removed wall's copper. With the builder gone or off its post and the anchor down, the anchor's 6 copper does it at 30 to 35, 54 to 59 or 78 to 83 copper. With the builder gone and the anchor up, the spare block's 1 copper does it at 30, 54 or 78. A wall placed in a fight is lost, and only the builder shoots the daggers, so in a fight the builder is worth more than the copper for a later wall.
- **What the change must add.** The observation has no block costs and no full health, so the layout gains the 24 copper, the 640 health, the 6 copper kept back and the 50 tiles. Step 4 gains the copper check, as the budget below runs down to 2 copper, where today's agent would ask for an anchor the core cannot pay for. No list of ground units is needed, because any enemy unit counts.
- **What stays specific to Maze.** The three tiles, the 50 tiles, the anchor, the post and the spare tiles do. In the record, the last decision before each fight, about 450 ticks ahead of it, has the nearest enemy at 44.4 to 48.7 tiles. The next larger distance is 52.4, about 2,850 ticks ahead of a fight. So 50 splits them, on this map only. At least four quiet decisions in a row follow each recorded fight before the next, and a renewal needs two, so a removed wall is back in time.

**The tiles.** A 2 by 2 wall covers its own tile and the next one right and up. So (113, 85) covers x 113 to 114 and y 85 to 86, (115, 86) covers x 115 to 116 and y 86 to 87, and (117, 86) covers x 117 to 118 and y 86 to 87. A script read the map from the pinned server jar and found all twelve tiles empty. No wall overlaps another, the core, the anchor or a spare tile. The first two are the best of every pair of large walls near the core that stays below y 88, judged by the shots that meet both, also with the aim moved 0.75 tiles up or down. From the 55 recorded dagger positions, every shot meets at least one of the three walls and 94% meet two or more.

A port of the game's ground path rules gives the recorded lane, y 89, for today's walls. It gives y 89 for the new ones too, and while either outer wall is down. With only the innermost wall left the lane is y 88. With the innermost wall gone it is y 84, under the shield, which is why that wall comes first in step 2.

## The budget

The model steps 10 ticks at a time with the recorded arrivals. Each dagger shoots 9 damage every 13 ticks along its line, the builder kills one dagger per 270 ticks, and each crawler costs a wall about 100. A wall farther out is shot at sooner. For today's agent it gives the recorded result: the core dies at tick 65,440, against 65,274 in the run.

For the new rule it gives these actions. At tick 66,000 the copper buys one wall, so the rule places one and no placement is refused.

| Tick | Action | Copper after |
|---|---|---|
| 0, 600 | Place all three walls, then the anchor | 122 |
| 36,600, 51,600 and 58,800 | Remove (115, 86) and (117, 86), place them 600 ticks later, then the anchor | 92, 62, then 32 |
| 66,000, 66,600 | Place (115, 86), then the anchor | 2 |

| Fight | Wall health before it | Dagger damage | Core after |
|---|---|---|---|
| Wave 4, tick 43,050 | 3,840 | 803 | 1,100 |
| Wave 5, tick 50,250 | 2,838 | 1,475 | 1,100 |
| Wave 6, tick 57,450 | 3,640 | 1,475 | 1,100 |
| Wave 7, tick 64,650 | 3,540 | 2,319 | 1,100 |
| Wave 8, to tick 72,000 | 2,106 | 346 | 1,100 |

So each recorded gap has standing wall behind it, and the run reaches tick 72,000 with 1,760 wall health and the whole core.

How wrong it can be:

- With damage 10% higher, kills 10% slower and crawlers 50% stronger, the core still has 700 at tick 72,000.
- With damage 20% higher and kills 20% slower, it has 85. Wave 8's mace, which the model leaves out, could add 222 by then, so that case is a loss.
- Of 60 mixes of damage 0.9 to 1.3, kill rate 0.8 to 1.1 and crawlers 1 to 2 times the estimate, 54 reach tick 72,000. Today's agent does in 4.
- If a worn wall refunded nothing, the middle case would end with the core at 211, and the 10% case would fail.

**Expected result:** `waves_run` 9. The model also reaches tick 79,200, where 10 would be counted, but it leaves out the mace, so this plan does not count on it.

## Rejected

Moving the walls onto the line was the earlier plan for this row. Alone it fails, because a fallen wall still leaves a gap until the fight ends, and worn walls still meet the largest wave. The same model gives the core's health at tick 72,000, or the tick it dies:

| Option | Middle case | 10% worse | Mixes of 60 |
|---|---|---|---|
| Today's tiles, renew worn walls | dies 68,400 | dies 65,170 | 5 |
| New tiles, no renewing | dies 65,330 | dies 71,960 | 30 |
| Bottom wall moved behind the top one, to (112, 86) | 840 | dies 65,560 | 25 |
| Only the first two new walls, renewed | 1,052 | 19 | 22 |
| **Three deep, renewed** | **1,100** | **700** | **54** |

## Measuring

The plan merges first. Then, from the checkout with the changed agent, one run at the metric's settings:

```sh
mise exec -- uv run python -m pytest -m integration games/mindustry/adapter/tests/test_recorded_run_integration.py -k scripted --basetemp=runs/bw91-measure -q
mise exec -- uv run python -c "import glob; from pathlib import Path; from bulwark_core.scoring import read_scores; r = read_scores(Path(glob.glob('runs/bw91-measure/scripted0/*')[0])); print(r.outcome, [(s.name, s.value) for s in r.scores])"
```

- **Success:** `waves_run` is 9 or more, and the replay test in the same pytest run passes.
- **Failure:** `waves_run` is 8 or less. The change does not merge and BW-91 stays open. The next plan starts from that run's log: the lane the daggers walked, which wall fell and when, the copper left and any refused action. The same agent is not run again in hope of another number.
- **A replay mismatch** is a bridge defect to fix first, not a score.

## Out of scope

Other maps and seeds, the map grid, action results, the builder's post and anchor, the plugin, the observation and the metric's settings.

## What is shown and what is inferred

- **Shown** by the run: the core's losses and when they came, the untouched bottom wall, the failed placement at tick 43,200, the daggers' positions and the enemy distances. The rules under "What the game allows" are read in the source, and the map tiles in the server jar.
- **Inferred:** the budget is a model, not a run. So are the unchanged lane, the walls each shot meets, and the refund on a worn wall, which no run has tried. The recorded wave 7 daggers hit the middle wall less often than the line model says, so its split between walls is looser than its totals.

## Consequences

The change replaces the shield tiles, adds the quiet check, the copper check and the renewal to `decide`, and updates its tests and module docs. The scripted baseline then spends its copper before walls fall, not after.
