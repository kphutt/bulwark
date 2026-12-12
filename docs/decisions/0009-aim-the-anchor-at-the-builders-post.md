---
type: record
status: active
created: 2026-12-11
---

# Aim the anchor so the builder always lands on its post

This is the second plan for BW-91, written before the change it names, as the backlog's Decide before measuring rule asks. It changes no code. It amends [0008](0008-stack-the-scripted-agents-walls-and-renew-worn-ones.md): the walls and the renewal rule stay, and step 4, the fixed anchor and the 6 copper kept for it are replaced.

## Status

Accepted

## Context

0008 expected `waves_run` 9. Its change was built at commit `0597066` and measured once, at Maze, seed 0. The replay matched, no action was refused, and it read **7**. The baseline reads 8. That change does not merge.

**What went wrong: the builder never reached its post.** It is the only thing that shoots the daggers. It settled at (106.8, 77.3), 11.6 tiles from its post at (107, 89).

- **How the game moves it.** While it has a block to build or remove, it keeps 25.5 tiles from that block ([`BuilderAI.java`](https://github.com/Anuken/Mindustry/blob/v160.8/core/src/mindustry/ai/types/BuilderAI.java#L127)). It only moves straight toward the block or straight away from it ([`AIController.java`](https://github.com/Anuken/Mindustry/blob/v160.8/core/src/mindustry/entities/units/AIController.java#L388)). So a build changes its distance from the block, never its direction. On its post, with nothing to build, it stays put.
- **Why the old walls worked.** The first old wall lay below the core's center, where the builder starts, so building it pushed the builder up and left. From there the anchor at (131, 84) pulled it onto the post. That was luck.
- **Why the new walls did not.** All three lie above the core's center, so they push it down and left. The same anchor then pulls it to y 77. Building or removing that anchor again only moves it along the same line.

The geometry alone gives both resting places:

| Layout | After the walls: computed, recorded | After the anchor: computed, recorded |
|---|---|---|
| Old | (89.8, 92.9), (89.9, 93.1) | (106.1, 89.5), (106.5, 89.4) |
| 0008 | (95.1, 74.3), (95.5, 74.4) | (106.4, 77.3), (106.8, 77.3) |

Two costs followed. The agent placed and removed the anchor in turn, at 3 copper a pair, so 122 copper fell to 29 by tick 36,600 and to 5 by 44,400. That left enough for one renewal. And from y 77 the builder's gun, which reaches 18.75 tiles, meets daggers later.

**Stacking and renewing got no fair test.** The core still had all 1,100 health at tick 57,000, where the baseline had 326. The one renewal worked: a wall worn to 524 gave back its 12 copper. There was no copper for a second.

## Decision

Keep 0008's three walls and its steps 1 to 3, with 1 copper kept back instead of 6. So step 2 places a wall while the copper left is at least 25, and step 3 removes one while it is at least 13. Replace step 4:

4. If steps 2 and 3 sent nothing, do one of these. As in 0008, never send a place the copper cannot pay for:
   - With no builder, place a conveyor, 1 copper, on the first free spare tile. Today's agent places the anchor first when it is down; with no fixed anchor, the conveyor is the only choice.
   - With the builder within 3 tiles of its post, send nothing.
   - Otherwise draw a line from the builder through its post, and take the tile 21.4 tiles beyond the post, rounded. Place a conveyor there. If a conveyor already stands there, remove it, which pulls the builder the same way.

The builder can only move along a line, so the agent picks the line that ends at the post. 21.4 is less than 25.5 because a conveyor is built as soon as it is in reach, and the builder then coasts on. Daggers do not aim at conveyors, crawlers do not either, and a conveyor is not solid, so it adds no cost to the enemy's path.

This also ends the copper drain. One conveyor puts the builder inside the 3 tiles, so the next decision sends nothing. A refused place costs nothing. If a landing ever missed, a try would cost 1 copper, not 6.

## The budget

The model is 0008's, with three things added: where the builder stands and what its gun reaches, no shooting while it builds, and crawler damage as recorded (two took 447 from three stacked walls, where 0008 assumed about 200). It calls the two agents' real `decide`. It uses 250 ticks for each dagger the builder kills.

| Check against the records | Model | Recorded |
|---|---|---|
| Baseline, core lost at tick | 65,520 | 65,274 |
| 0008's change, core lost at tick | 58,070 | 58,103 |
| Dagger damage, 11 fights, each from its recorded start | 9,788 | 9,487 |

Single fights are off by 8% on average and 30% at worst. The fit is looser than the loss ticks look. The values were set from these same two runs, the model renews two walls at tick 36,600 of the second run where the game renewed one, and a kill time 10% different can move a modelled loss by a wave.

For the new rule the model gives these actions. Each renewal takes three decisions: remove, place, aim.

| Tick of the first action | Action | Copper after |
|---|---|---|
| 0, 600 | Place three walls, aim at (121, 106) | 127 |
| 36,600 | Renew (117, 86), aim | 114 |
| 43,800 | Renew (115, 86), aim | 101 |
| 47,400 | Renew (117, 86), aim | 88 |
| 51,600 | Renew (117, 86), aim | 75 |
| 58,800 | Place (117, 86), which fell, renew (115, 86), aim | 39 |
| 61,800 | Renew (117, 86), aim | 27 |
| 66,000 | Renew (115, 86) and (117, 86), aim | 3 |

An aim that removes an old conveyor costs nothing, as at 58,800 and after. At tick 72,000 the core has 1,100 health and the walls 2,373.

- With damage 10% higher, kills 10% slower and crawlers 50% stronger, the core has 780 at tick 72,000.
- With damage 20% higher, kills 20% slower and crawlers 50% stronger, it has 751.
- With damage 30% higher, kills 30% slower and crawlers twice as strong, it dies at 65,070, which reads 8.
- Of 0008's 60 mixes, 59 reach tick 72,000. The baseline does in 2 and 0008's change in none.

**Expected result:** `waves_run` 9, with 8 to 10 as the range. The model loses the core at tick 79,430, just past the 79,200 where 10 is counted, but it leaves out wave 8's mace, so this plan does not count on 10.

## Rejected

- **Another fixed anchor.** Each renewal changes the builder's direction. By the same geometry, the best free tile on the map still lets it stray 6 tiles from its post within three renewals.
- **Another wall order.** That fixes the first landing only.
- **Moving the post to where the builder lands.** From y 77 the gun reaches too few daggers, as the run showed.

## Measuring

The plan merges first. Then one run, from the checkout with the changed agent:

```sh
mise exec -- uv run python -m pytest -m integration games/mindustry/adapter/tests/test_recorded_run_integration.py -k scripted --basetemp=runs/bw91-post-measure -q
mise exec -- uv run python -c "import glob; from pathlib import Path; from bulwark_core.scoring import read_scores; r = read_scores(Path(glob.glob('runs/bw91-post-measure/scripted0/*')[0])); print(r.outcome, [(s.name, s.value) for s in r.scores])"
```

- **Success:** `waves_run` is 9 or more, and the replay test in the same pytest run passes.
- **Failure:** `waves_run` is 8 or less. The change does not merge, and the stop rule applies. The same agent is not run again in hope of another number.
- **A replay mismatch** is a bridge defect to fix first, not a score.

**Stop rule.** If this misses too, there is no further plan that moves walls or the builder. Two measured tries would then have failed to turn 200 copper into a ninth wave, so the target is the thing to question. BW-91 goes On hold with both failed runs named, and the baseline stays at 8. It reopens only for a new means, such as a map with copper ore. The feature it serves needs a new Done when, chosen in its own change.

## Out of scope

Other maps and seeds, the shield tiles, the 640 health, the 50 tiles, the plugin, the observation, action results and the metric's settings.

## What is shown and what is inferred

- **Shown** by the two runs: the resting places, the copper drain, the 12 copper back from a worn wall, the crawlers' damage, and the lane, still y 89 with the new walls.
- **Probed** on one server, stopped by tick 13,200, before the first enemy spawns. It ran 0008's walls, then 18 rounds of renewing one, two or three walls. The aim brought the builder within 1.0 tile of its post all 21 times, four of them by removing a conveyor. Each aim by placing cost 1 copper, and each renewed wall cost 12 and stood at full health two decisions later.
- **Read in the source or the map:** what daggers and crawlers aim at, and that every tile the rule can pick is free when the builder starts a renewal within 1 tile of its post. Within 1.5 tiles, 4 of 791 cases pick rock. The place would be refused and the builder would stay away until the next renewal.
- **Inferred:** the fights, which are a model. So is the time a renewal has between fights late in the run, and that the mace changes little before tick 72,000.

## Consequences

`Layout` loses the anchor and its cost and gains the 21.4 tiles. `decide` gets the new step 4, with its tests and module docs. The change starts from commit `0597066`.
