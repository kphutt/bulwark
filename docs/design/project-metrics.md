---
type: explanation
status: active
created: 2026-12-22
---

# Project metrics: the numbers bulwark steers by

This is a plan. Nothing here is built or measured yet, except the values marked with a source. It picks two numbers, says which decision each one changes, and names the command that will produce it. A number that changes no decision is left out.

## What the metric in use has changed

The metric in use is `waves_run` for `ScriptedAgent` on Maze at seed 0, in a run whose replay matches. The [notes](../../bulwark-notes.md) hold its settings and its value, 9.

| Date | What it changed | Evidence |
|---|---|---|
| 2026-11-29 | It set the first agent's target: 5 waves, 3 above the 2 a do-nothing agent runs | The notes, and `TARGET_WAVES` in `test_agents_integration.py` |
| 2026-12-11 | It refused a merge. A change expected to read 9 read 7, below the 8 it had to beat | [Decision 0009](../decisions/0009-aim-the-anchor-at-the-builders-post.md) |
| 2026-12-11 | It let the next change merge at 9, and the value in the notes rose from 8 to 9 | [#89](https://github.com/kphutt/bulwark/pull/89) |
| 2026-12-22 | Three later targets copy it: 9 for the baseline feature and for the play command, and 3 for a first model agent | The [backlog](../../bulwark-backlog.md)'s Features table |

It has not changed the order of work. The first 2026-12-11 order in the notes made the one row that moved the metric wait behind docs and CI rows, and every order since ranks rows by how many other rows wait on them. No open row that is ready to build moves the metric today.

So it works as a gate on one agent's changes. It does not say what to build next.

## Why one seed is not enough

- **The 9 is close to an 8.** Wave 9 runs at tick 72,000. On seed 0 the core fell in the decision that ended at tick 73,200, so at most 1,200 ticks later ([pack README](../../games/mindustry/README.md#the-scripted-agent)). Waves are 7,200 ticks apart.
- **The agent was fitted to this one case.** Its layout is fixed coordinates for Maze, and decision 0009 set its model from two runs at seed 0.
- **The one seed sweep in the repo could not tell seeds apart.** [#61](https://github.com/kphutt/bulwark/pull/61) read 7 on seeds 0 to 7, but its cap of 60,000 steps ends every run before wave 8, which runs at tick 64,800. It also came before [#66](https://github.com/kphutt/bulwark/pull/66) changed the reset.
- **Seeds do change a game.** On Fork, seed 1 kept its core to tick 45,000, while seeds 2 and 3 lost it at ticks 34,876 and 31,539 ([bridge doc](mindustry-bridge.md#after-the-fix)).

Research on game-playing agents found the same traps. A game that always plays out the same way lets an agent score well from memory, and the score does not show it ([Machado and others, 2018, section 5](https://arxiv.org/abs/1709.06009)). Testing on the levels an agent was built on says little about new ones ([Cobbe and others, 2019](https://arxiv.org/abs/1812.02341)). A single figure from a few runs can point the wrong way, so the spread is reported with it ([Henderson and others, 2018](https://arxiv.org/abs/1709.06560); [Agarwal and others, 2021](https://arxiv.org/abs/2108.13264)).

## The two numbers

Both come from one sweep: `ScriptedAgent` on Maze at seeds 0 to 7, the seeds #61 used, at the metric's settings (`steps_per_decision` 600, played until the game ends). Each run is recorded, then replayed.

| | 1. Replays that match | 2. The baseline's floor |
|---|---|---|
| Question | Can a score from this code be believed? | Is 9 the agent, or the seed? |
| How it is counted | Runs of the sweep whose replay matches, out of 8 | The lowest `waves_run` among the 8 runs. A run counts only if it ended in a game over and its replay matched |
| Pass mark | 8 of 8 | 9, the value the README and three targets quote |
| Decision it changes | Whether any score is quoted, and what is built next | What the project claims, the bar a new agent must beat, and whether an agent change merges |
| Result that changes it | One miss. No score from that commit is quoted, and the fix goes to the top of Ready to build, as BW-89 did when 20 of 66 pairs differed | Below 9: the README and the three targets quote the floor instead. At 9 or more: the baseline is settled, and Maze gets no more wall plans, as decision 0009's stop rule already leans. Either way, a later agent change merges only if the floor does not drop |
| Data source | `replay_run` on each run folder | `read_scores` on each run folder |
| Today's value | Seed 0: matched, at commit 3d40492 (#89). Seeds 1 to 7: not measured | Seed 0: 9, at commit 3d40492 (#89). Seeds 1 to 7: not measured |

**The command.** One committed integration test, the way decisions 0008 and 0009 measured, so users get no new tool:

```sh
mise exec -- uv run python -m pytest -m integration games/mindustry/adapter/tests/test_baseline_sweep_integration.py
```

This file does not exist yet. It prints one line per seed, with `waves_run`, the outcome, the last tick and the replay result, and it fails unless both pass marks hold. Run folders are not committed. The game repeats, so the commit and this command are the record, and the values go in this doc and the notes. How long the sweep takes is not measured.

**Known-bad cases.** The pass-or-fail part is a plain function over run folders, so fast tests can feed it made-up folders. Each of these must fail:

- For number 1: a log with one observation changed after the run.
- For number 2: a seed that reads 8, a missing seed, and a run the step cap stopped.
- On a real server: `IdleAgent` through the same sweep. It reads 2 on seeds 0, 1 and 2 (pack README), so it must fail the mark of 9.

## How the numbers could mislead

- **A step cap flattens the floor,** as in #61. A capped run also has no outcome, and `compare_runs` ranks that above a loss. So a run the cap stops fails the sweep.
- **The floor is not skill.** It is still one hand-laid agent on one map. After the first sweep, seeds 1 to 7 are no longer unseen either. The guard is the rule the repo already has: merge the plan, measure once, never run again in hope of a better number.
- **Eight seeds are eight samples.** Running a seed twice adds nothing, because the game repeats. The sweep prints every seed, so a floor that rests on one odd seed can be seen.
- **Seeds might change nothing on Maze.** If all eight runs end at the same tick, the sweep is one run counted eight times. The plan then needs maps, not seeds.
- **`waves_run` is coarse.** It counts the wave that destroys the core, and waves are far apart. The last tick is printed so a near miss shows, but it is not a pass mark.
- **A match is not a good run.** A do-nothing agent always replays. Number 1 only says number 2 can be trusted.
- **The mark could be edited.** It only rises. Lowering it weakens a check, and takes its own pull request that says so.

## Considered and dropped

- **`waves_run` at seed 0 alone:** kept as one of the eight seeds. Alone, it cannot tell a lucky seed from a good agent.
- **Maps where an agent beats `IdleAgent`:** the answer is known without measuring, since only Maze has a layout. It becomes a number when an agent needs no layout.
- **Size of one observation, to cost a model-driven run:** its pass mark is a spending limit, which is the maintainer's to set.
- **Ticks survived:** finer than waves, but the event log's step total is not exact at a game's end (BW-63), and no decision so far turned on less than a wave.
- **Ticks per second:** no open decision reads it.
- **Mutation results and test time:** already gates on each change, with their own lines in the notes.
- **Rows that wait on a row:** already orders Ready to build. It is a count, not a goal.
- **Count of agents or packs with a recorded run:** it rises whichever roadmap item is built, so it cannot pick one.

Neither number orders the roadmap's four open items. No data in the repo can yet, so that stays the maintainer's call.

## Open questions for the maintainer

1. A model-driven agent may not repeat from run to run. One run per seed then stops being enough, and more runs cost money. How many runs may one measurement spend?
2. If the play command of BW-101 is built, should the sweep become that command run once per seed?
3. May the sweep run on GitHub through the hand-started integration workflow, or only on a contributor's machine?
