---
type: record
status: active
created: 2026-12-24
---

# Time a whole scripted game on Maze, calls and waits included

This is the plan for BW-113, written before the option it names and before any run of it, as the backlog's Decide before measuring rule asks. It changes no code.

## Status

Accepted

## Context

**The question.** How long does one real game take, and how many game ticks per second is that? The answer is for a reader of the README who wants to know what to expect before running a game. The README's 72,000 ticks per second times bare steps on Fork, with the wave timer off and nothing built.

**What is known.** `ScriptedAgent` on Maze at seed 0, at 600 ticks per decision, loses its core in the decision that ends at tick 73,200, with 9 waves run ([pack README](../../games/mindustry/README.md#the-scripted-agent)). That is 122 decisions. [Decision 0014](0014-the-plugin-fixes-the-order-of-a-buildings-neighbours.md#the-results) lists 7,314 to 9,267 ticks per second for scripted Maze. They came with other work on the machine, and the record does not say what was timed, so they are not the answer. They do say to expect a number far below 72,000.

**Why the calls matter.** A paused server serves a request at its next frame, so each call can wait up to 1/60 s. The loop sends one request at a time. A game of 122 steps and 122 observations can wait about 4 s in all, before any action is counted. The benchmark's 10,000-tick steps hide most of that wait.

## Decision

Add the option `--scripted-game` to `python -m bulwark_mindustry.benchmark`. It plays whole games through the core's `run_episode`, with `ScriptedAgent`, `MindustryScorer`, Maze, seed 0, no reset settings, 600 steps per decision and a cap of 120,000 steps.

**What is timed**

- **Clock.** `time.perf_counter()` in the Python process, as the benchmark uses now.
- **Start.** When the bridge's `reset` call returns. **Stop.** When `run_episode` returns.
- **In.** Every step, observe and action call, their waits, the adapter's and the agent's own work, the final observation and the score.
- **Out.** The plugin build, the server's start and stop, and `reset`, which happen once however long the game is. The reset's seconds are printed on their own. Writing a run folder is out too, because it would time the disk: the option passes no `record`.
- **Ticks.** The `tick` of the final observation. `Episode.steps` counts the ticks asked for, and the last step stops early.

**The split.** A small class wraps the `BridgeClient`, passes on `call` and `close`, and keeps the method, the seconds and the reply of each call. `MindustryAdapter` takes any such bridge. The client opens with `STEP_READ_TIMEOUT_SECONDS`, as `MindustryAdapter.connect` does. From the calls after `reset`, over all plays together, the option prints the share of the time in `step`, in `observe`, in actions (`place`, `remove` and `rotate`), and in everything else, with the number of calls of each kind. The waits stay inside the calls.

**The slowest step.** The option prints the slowest full 600-tick step of all plays: its ticks per second, its play and the tick it ended at. The last step of a game is left out, because a few ticks and one wait would give a rate that means nothing. It also prints the lowest step-only rate of any play: a play's ticks divided by its seconds in `step`.

**Plays.** Nine, one after the other, each on a fresh server that is stopped before the next one starts. No play is a warm-up and none is left out. A reader who plays one game meets a cold JVM too. `--runs` sets the number of plays, with its default of 9.

**What it prints.** Nothing about speed until every play is done. Then one line for each play, with its ticks, seconds, ticks per second, reset seconds and `waves_run`. Then the median and the full range of the ticks per second and of the seconds, the split, the slowest step, the lowest step-only rate, and the CPU, core count and OS line that `describe_machine` gives.

`--map` with `--scripted-game` is refused, because the agent has a layout for Maze only. Without `--scripted-game` the command works as it does today.

## The run

- **Machine.** The one the 72,000 came from: an AMD Ryzen 7 7800X3D with 16 logical cores, on Windows 11. The docs give the line the run prints.
- **Quiet.** No other server, build, test run or other heavy program. The system's own CPU meter must read under 5% for the minute before the start, and the pull request gives that reading.
- **Code.** This plan merges before the option runs at all. The option is committed before the run, and the pull request names the commit. Tries while building it use `--runs 1`, do not count, and are listed as tries. If the timed code changes after the run, the run is done again and both are listed.

```sh
mise exec -- uv run python -m bulwark_mindustry.benchmark --scripted-game
```

The first valid run of nine is the result, whatever its spread.

**What makes a run invalid.** The option stops with an error, and prints no speed, if:

- a play does not end in a game over with an outcome and a final observation, or reaches the cap;
- two plays end at different ticks, or with a different `waves_run`;
- a call fails.

Two more are for whoever runs it. A `waves_run` other than 9 means it is not the published baseline game, so find out why first. Other heavy work that starts during the run also spoils it, but only if the run is stopped before it prints.

An invalid run is thrown out whole, its cause is written in the pull request, and all nine plays start again. **No play and no run is dropped for being slow.**

## How the result is worded

The README rounds to two digits and the bridge doc gives the exact values. In the README, after the 72,000:

> A whole game is slower. The scripted agent's game on Maze, at 600 ticks per decision, took about S seconds, or about N ticks per second, with its observations, actions and waits counted.

The bridge doc adds that the two are not a before and after. One is Fork with waves off and nothing built, in 10,000-tick steps on a warmed-up server, on the code of 2026-11-29. The other is Maze with a scripted game, in 600-tick steps on fresh servers, on the code of the run. The run does not separate the causes of the gap. The number is for one agent on one map: shorter steps mean more waits, and a slow agent, such as a language model, adds its own time. A recorded game takes a little longer.

## What the result changes

| Result | What follows |
|---|---|
| Any valid result | The README and the bridge doc give it. The bridge doc names the largest part of the split as the first place to look for speed |
| The median is 40,211 or more, inside the idle benchmark's range | The README says instead that a game runs about as fast as idle steps, and the pull request proposes a row to remove the option, since it tells a reader nothing new |
| The slowest step runs at 8,300 or more | The 120 s read timeout still holds. If the figure is below 40,211, the architecture doc gives it as the new slowest |
| The slowest step runs below 8,300, and the lowest step-only rate is 8,300 or more | The timeout stays. The architecture doc says that single steps ran below the rate it assumes, gives the figure and its tick, and says that 120 s covers a 1,000,000-tick request at a whole game's rate |
| The lowest step-only rate is below 8,300 | The architecture doc says that 120 s does not cover a 1,000,000-tick request in a game this busy. The pull request proposes a row to choose between a longer timeout and smaller requests. It changes neither value itself |

One step's rate includes its wait and, early in a game, the JVM's warm-up, so it makes a long request look slower than it would be. The game measured here is not at risk in any of these cases: a 600-tick step reaches 120 s only below 5 ticks per second.

## The second pull request

It adds the option, its unit tests on a stand-in bridge with no server, and the result, and corrects:

- the README's speed paragraph;
- the bridge doc: "Measured speed", with its last paragraph that says no waves-on figure is possible, the speed row under "Proof results", and the bullet under "Speed and seeding";
- the architecture doc: the unthrottled sentence under "Capabilities", and the read timeout bullet under "Finding and building an adapter";
- the docstrings of `benchmark.py` and of `STEP_READ_TIMEOUT_SECONDS`, and the unit test in `test_lookup.py` on the slowest timed speed, if the slowest step is below 40,211.

Accepted decision records stay as they are. It uses the standard library and the workspace's own packages only.

## Choices

- 2026-12-24. Decision: time from the return of `reset` to the return of `run_episode`, with no recording. Data: `run_episode` in `loop.py` makes every call of a game between those two points, and writes the run folder only when it is given a `record`. Cost accepted: a reader adds the server start, and a recorded game takes a little longer. Revisit: if a command that plays a run prints its own time.
- 2026-12-24. Decision: 600 steps per decision. Data: the pack README and the project's metric use it, and the 9 waves were measured with it. Cost accepted: the rate holds for that step length only. Revisit: if the metric's settings change.
- 2026-12-24. Decision: a cap of 120,000 steps. Data: `test_recorded_run_integration.py` uses it, and the game ends by tick 73,200. Cost accepted: a play that reaches it is invalid. Revisit: if the agent outlasts it.
- 2026-12-24. Decision: a fresh server for each play, and no warm-up play. Data: the bridge doc found that the first timed step of a server is often the slowest, so a warmed-up server would flatter the time of a first game. Cost accepted: nine server starts, and a number that is lower than a warm server's. Revisit: if games are usually played many to a server.
- 2026-12-24. Decision: 8,300 ticks per second is the line for the read timeout. Data: 1,000,000 ticks in 120 s is 8,333, from `MAX_STEP_TICKS` and `STEP_READ_TIMEOUT_SECONDS`. Cost accepted: one slow step can change the doc's text. Revisit: if either value changes.
- 2026-12-24. Decision: 40,211 ticks per second is the line for "about as fast as idle steps". Data: it is the slowest of the 27 idle steps in the bridge doc. Cost accepted: it is the bottom of the idle range, so the line is generous. Revisit: if the idle benchmark is run again.
- 2026-12-24. Dial (calibrate, then fix): plays in a run = 9. Lives: `RUNS` in `benchmark.py`. Moves on: a range wider than half the median, which asks for more plays in a later measurement, never in this one. Adjusted by: an agent, in a pull request. Fixes when: the first valid run.
- 2026-12-24. Dial (calibrate, then fix): the most CPU in use before the start = 5%. Lives: this record. Moves on: a machine that cannot get under it with nothing else open, or an invalid run traced to other work. Adjusted by: whoever does the run, before it starts, with the reason in the pull request. Fixes when: the first valid run.

## Consequences

The benchmark has one more mode to keep working. Other maps, seeds, agents and step lengths, a new idle figure and any speed-up are out of scope. Until the second pull request merges, the docs still say that no waves-on figure exists.
