---
type: explanation
status: active
created: 2026-11-10
---

# Architecture: the core and the game packs

This is the plan for how bulwark is split. Built so far: the run records, the event log, the adapter interface, the adapter lookup, the agent interface, the run loop, replay, scoring and the first pack, for Mindustry. The game knowledge is not built yet, and there is no second pack to test the split. The aim is one clear line between what every game can reuse and what belongs to a single game.

## The split

bulwark has one core and one pack per game.

```text
+-------------------------- core (any game) ---------------------------+
|  run loop  |  adapter interface  |  run records  |  event log        |
|  scoring and outcome  |  storage  |  agent interface                  |
+-----------------------------------+-----------------------------------+
                                    |  the adapter interface
                +-------------------+-------------------+
                |                                       |
   +------------v-------------+            +------------v-------------+
   | games/mindustry/         |            | games/<next game>/       |
   | adapter, plugin bridge,  |            | adapter, its own way in, |
   | maps, game knowledge     |            | maps, game knowledge     |
   +--------------------------+            +--------------------------+
```

The core never imports a pack. A pack imports the core and provides its adapter interface. The run loop finds the pack's adapter by entry point: the pack's package declares its adapter under a game name, and the run settings name the game. [Decision 0003](../decisions/0003-a-uv-workspace-with-one-member-per-license-folder.md) records the Python project layout and this lookup.

The split is also a license line. The core is MIT, and each pack uses the license its game requires. The Mindustry pack is GPL-3.0-or-later. Because the core never imports a pack, no pack's license reaches into the core. [Decision 0001](../decisions/0001-license-by-folder-mit-core-and-per-game-packs.md) has the details.

## The test for where a thing goes

Ask three questions, in order.

1. Does it name a thing from one game, such as a turret, a wave or copper ore? Then it goes in that game's pack.
2. Would a second game need it unchanged? Then it goes in the core.
3. Not sure? It starts in the pack. It moves to the core once a second pack needs the same thing.

The third rule keeps guesses out of the core. With one game, a shared shape is only a guess. A second game is the evidence.

## What belongs in the core

| Piece | What it does | Example |
|---|---|---|
| Run loop | Asks the adapter for an observation, asks the agent for actions, sends them, and advances the game | One loop runs a Mindustry game and any later game the same way |
| Adapter interface | The methods every game provides, plus the capabilities it reports | `reset`, `observe`, `act`, `step`, `capabilities` |
| Agent interface | How a policy receives an observation and returns actions | A scripted agent and a model-driven agent plug in the same way |
| [Run records](../decisions/0004-a-json-run-record-and-a-json-lines-event-log.md) | One record per run: game, pack version, map, seed, settings, the adapter's capabilities, code commit | Two runs can be compared because both record the same fields |
| [Event log](../decisions/0004-a-json-run-record-and-a-json-lines-event-log.md) | An append-only list of what happened at each step | Step 120: observation received, two actions sent, one refused |
| [Scoring and outcome](../decisions/0007-a-pack-declares-ranked-scores-and-runs-compare-on-outcome-then-scores.md) | The shape of a result and how two results compare | Outcome is win, loss or none, plus named scores, each higher or lower is better |
| Storage | Where run records and logs are written, and their file layout | Every run gets its own folder under `runs/` |

## What belongs in a game pack

| Piece | What it does | Mindustry example |
|---|---|---|
| Adapter | Provides the core interface for one game | Turns a core `step` into "run N ticks, then pause" |
| Bridge or plugin | The code that reaches into the game itself | A Java plugin on the headless server, talking over a local socket |
| Wire protocol | How the adapter and the bridge exchange messages | Length-prefixed JSON, with an optional compact map grid |
| Observation schema | What the agent can see | Units, enemy waves and their paths, buildings, resources, core health |
| Action vocabulary | What the agent can do | Place a turret, remove a block, set a conveyor's direction |
| Maps | The levels the pack can load | The maps used for repeatable test runs |
| Game knowledge | Facts about the game an agent can use | Block costs, enemy types, which turret counters which enemy |
| Score functions | How the game's state becomes the named scores | Waves survived, core health left, resources spent |

## The adapter interface

The interface is built, in `core/src/bulwark_core/adapter.py`. It started as a sketch, and the first [Mindustry bridge proof](mindustry-bridge.md#proof-results) changed it. A pack's adapter class provides these methods.

| Method | Behavior |
|---|---|
| `capabilities` | Report what the game supports, so the caller picks the right way to run it. It may be called at any time, before `reset` too |
| `reset` | Start a new episode from a map, a seed and settings. Return the settings with every default filled in, and the first observation |
| `observe` | Return the current observation, in the pack's schema. It runs no steps |
| `act` | Send a list of actions. Return one result per action, in order: accepted, or refused with the pack's reason. An action the pack cannot read is refused, not an error. It runs no steps |
| `step` | Advance the game by a number of steps, then return. Say whether the episode ended. A pack defines what one step is |

Observations and actions are bytes in the pack's schema, as [decision 0004](../decisions/0004-a-json-run-record-and-a-json-lines-event-log.md) sets. The core records them, but it does not read inside them. An agent written for one pack decodes them with that pack's own code. Scoring is the one place the core sees game values, and only as the numbers the pack's scorer gives. [Scoring and comparing runs](#scoring-and-comparing-runs) has the details.

`step` returns a `StepResult`. It says whether the episode ended, and the step that ends it also carries the final observation and the outcome, described below.

`reset` returns the settings with their defaults filled in, because the run record must hold the value each setting had. So the caller writes `run.json` after `reset` returns, and before the first event.

### How an episode ends

A step can end the episode before all its steps have run. The proof found this in Mindustry: a step stops when the map ends, with the bridge's `-32001` error. So `step` returns a result that says whether the episode ended. It does not say how many steps ran. After a step that ended the episode, the caller calls only `capabilities` or `reset`.

An episode can also end between two calls. The proof found that too: after a game over, Mindustry's server loaded its next map by itself, on a wall-clock timer, and the next request then saw another map. The plugin now turns that timer off, but a person at the server's console can still load a map at any moment, and a game that cannot pause can end an episode at any moment too. So the interface never hands back another episode's data:

- `observe` and `act` raise `EpisodeEndedError` when the episode has ended since the last step.
- `step` returns a result that says the episode ended.

The pack finds the change, since only it can read the game. The Mindustry adapter, in `games/mindustry/adapter/src/bulwark_mindustry/adapter.py`, compares the plugin's count of map loads in `observe`, and has the plugin refuse an action or a step sent for another map. The tick in a step's reply is a second check. The bridge also reports a game over in the step reply, and stops the step at the tick the game ended in, so a lost or won game ends the episode in that step. The map then stays loaded until the next `reset`.

### The final observation and the outcome

The step that ends the episode carries what the pack knows of the end, as [decision 0006](../decisions/0006-an-ended-step-carries-the-final-observation-and-the-outcome.md) sets. The caller still calls only `capabilities` or `reset` afterwards, and never observes after the end.

- `observation` is the final observation, in the pack's schema, read as the episode ended. It is None when the pack can no longer read it, such as when the map went away.
- `outcome` is `win` or `loss`: how the game decided the episode, for the agent. It is None when the game decided neither, such as when another map loaded.

A step that did not end the episode carries neither. Only the ending step carries them, so a later step reports `ended` alone.

This is how a win or a loss is reported: the pack turns its game's result into one of the two values, and the core never sees the game's own words for it. The Mindustry adapter reports a win when the step reply's `winner` is the team its reset observation named, no outcome when the winner is `derelict`, the team the plugin names when no team is left, and a loss for any other winner. On a game over it observes once more, inside `step`, while the plugin keeps the map loaded, for the final observation. A map that ended or went part way through a step gives neither.

The loop returns the outcome with the episode, and a recorded run's event log holds it in its `end` entry, beside the scores, as [decision 0007](../decisions/0007-a-pack-declares-ranked-scores-and-runs-compare-on-outcome-then-scores.md) sets. The run record does not, since it is written before the run. A run the loop stops at its step limit has no outcome, and its `end` reason is `stopped`.

## Capabilities

Games differ in what they allow. A pack reports its game's capabilities, and the caller adapts.

| Capability | What it means | Mindustry |
|---|---|---|
| Can pause | The game waits between calls, so a step runs its count of steps and then holds, unless the episode ends first | Yes |
| Fixed step | Each step is the same length of game time | Yes, one step is one tick at 1/60 of a second |
| Seeded | Whether the same map, seed, settings and actions give the same run, as measured: yes, no, or not measured | Yes for most runs measured with the plugin's fixes: they repeat at every step, on one server or on two. The runs measured are few, and the [bridge doc](mindustry-bridge.md#what-a-run-can-rely-on) lists them and what is not yet measured |

Seeded has three values because the plan said yes, and the first measurement said no. Mindustry said yes only after a fix, and a second measurement. Later measurements of other kinds of runs found more causes, and each had its own fix. Yes and no are both results of a measurement. A pack that has not measured says so, and never claims yes. Only yes lets a caller expect a replay to match.

A game that can pause runs in turns: observe, decide, act, step. A game that cannot pause runs in real time, and the agent acts while the game moves on. The core never assumes a game can pause: the run loop reads the capability before it starts, and [The run loop](#the-run-loop) says what it does for a game that cannot.

The sketch had two more capabilities: unthrottled, for a game that runs ticks back to back, and the observation kind, full state or screen pixels. Nothing in the core reads either yet, so they are not in the interface. Mindustry is unthrottled, at about 72,000 ticks per second in bare steps with the wave timer off, and about 9,400 over a whole scripted game with its calls and waits counted ([measured speed](mindustry-bridge.md#measured-speed)), and sends full state.

## The run loop

The loop and the agent interface are built, in `core/src/bulwark_core/loop.py`. `run_episode` runs one episode of a game through its adapter, with one agent.

### The agent interface

An agent has one method, `decide`. It takes an observation, as the pack's bytes, and returns the actions to send, in order, each as the pack's bytes. An empty list sends none. An agent written for one pack decodes and encodes them with that pack's code, so a scripted agent and a model-driven agent plug in the same way, and the core never reads inside either.

### One decision

1. The loop asks the adapter for its capabilities, then calls `reset`. The first observation is the one `reset` returns.
2. The agent decides on the observation.
3. If the agent returned any actions, the loop sends them with `act`.
4. The loop calls `step` with the steps per decision.
5. If the step ended the episode, the loop stops, with the step's final observation and outcome. Otherwise it calls `observe`, and the next decision starts at step 2.

A decision is always a fixed number of steps, `steps_per_decision`. It is a loop setting with no default, because one step means a different length of time in each game. One Mindustry step is one tick, so 60 steps is one second of game time. This is the same shape as [PySC2's `step_mul`](https://github.com/google-deepmind/pysc2/blob/master/docs/environment.md), the game steps per agent step, and the [Arcade Learning Environment's `frameskip`](https://github.com/Farama-Foundation/Arcade-Learning-Environment/blob/master/docs/environments.md), which repeats an action for a set number of frames. The count is fixed so that it is an input the run record holds, and a repeat of the run makes the same calls.

The loop stops in one of three ways:

- The episode ended. A step said so, or `observe` or `act` raised `EpisodeEndedError` because it ended between two calls. The latter has no final observation or outcome.
- The loop asked for `max_steps` steps in all, the loop's other setting. The last step asks for only the steps left, so the total is exact. None means no limit.
- The adapter or the agent raised an error, or a person interrupted the run. The loop raises it again, after it records the end.

The loop counts the steps it asked for. A step that ended the episode may have run fewer, which the interface does not report, so on such a run the count can be higher than the steps that ran.

### A game that cannot pause

The loop refuses a game that cannot pause. `run_episode` raises `CannotPauseError` before it calls `reset`, so nothing starts and nothing is recorded.

The reason is the step count. In a game that cannot pause, the game moves on while the agent decides, so a step's count is no longer the number of steps that ran. [PySC2](https://github.com/google-deepmind/pysc2/blob/master/pysc2/env/sc2_env.py) says the same of its real-time mode: the game loops each `step` advances "won't necessarily match the step_mul specified". The event log counts each `step` entry's steps as run, and a repeat of the run depends on that count. A loop for such a game needs the adapter to report the steps that ran, and a game to test it on. No pack has one yet.

### Recording a run

Given a `Recording`, the loop writes the run folder as [decision 0004](../decisions/0004-a-json-run-record-and-a-json-lines-event-log.md) sets. Without one it records nothing.

- After `reset` returns, it writes `run.json` with `start_run`. A `reset` that fails records nothing.
- It then logs, with `EventLogWriter`, a `reset` entry and the first observation, and for each decision the actions, the results, the step and the next observation. After the ending step it logs the final observation, when there is one, then the `end` entry.
- The `end` reason is `done` when the episode ended, `stopped` when the loop reached `max_steps` or a person interrupted the run, and `error` when the adapter, the agent or the scorer raised an error, with its type and message.
- A `done` or `stopped` end holds the scores of the last logged observation. A `done` end also holds the outcome. An `error` end holds neither.

The record's `settings` holds three objects, so no name in one can clash with a name in another:

| Key | What it holds |
|---|---|
| `adapter` | The settings `reset` returned, with the pack's defaults filled in |
| `agent` | The agent's configuration, as the `Recording` gives it |
| `loop` | `steps_per_decision` and `max_steps` |

The record's `capabilities` holds what the adapter reported before `reset`: `can_pause`, `fixed_step` and `seeded`. So a reader can tell from the folder alone whether the adapter said a replay could be expected to match. This is version 2 of the record, `bulwark-run/2`, as [decision 0012](../decisions/0012-the-run-record-holds-the-adapters-capabilities.md) sets. A version 1 record still reads, with no capabilities: `RunRecord.capabilities` is None, which means the record does not say.

The record's `game` and `pack` come from the adapter lookup, never from the caller: the `Recording` holds the lookup's result, and the loop refuses, before `reset`, an adapter whose type is not exactly the class the lookup found. A subclass is refused too, since it can run code from another distribution than the one the record would name. [Finding and building an adapter](#finding-and-building-an-adapter) has the lookup. The record's `core` is the installed `bulwark-core`, unless the caller passes another. The caller supplies the rest of the record: the commit and the patch of uncommitted changes. `bulwark_core.code_state.capture_code_state` reads the commit and builds the patch.

### Replaying a run

`bulwark_core.replay.replay_run` replays a run folder through an adapter. [Decision 0004](../decisions/0004-a-json-run-record-and-a-json-lines-event-log.md)'s "Repeating a run" gives a new run the same inputs. A replay also sends the same actions, so it can check the game's side of the log:

- It resets with the record's `map`, `seed` and `settings.adapter`, and the settings `reset` resolves must equal those.
- It sends each logged `actions` entry with `act`, and each logged `step` count with `step`, then observes as the loop did. It needs no agent, so it works for any pack and any agent.
- Every observation must be the same bytes as the log's, at the same place, and every `act` must give the logged results. A `done` end must find the episode ended with the logged outcome, and a `stopped` end must find it still running.

It returns the first entry that differs, or none. It stops there, because the game no longer follows the log after it. Before `reset`, it refuses a run it cannot repeat: one whose installed game, pack or core differ from the record, whose adapter is not exactly the class found, whose log has no end or ended in an error, or whose adapter cannot pause or does not report seeded runs as repeating.

### Finding and building an adapter

The lookup is built, in `core/src/bulwark_core/lookup.py`, as [decision 0003](../decisions/0003-a-uv-workspace-with-one-member-per-license-folder.md) sets. `find_adapter(game)` reads the `bulwark.adapters` entry point group and loads the one entry named `game`.

- It returns the entry's name, the name and version of the distribution that declared it, and the adapter class. A recorded run writes the first as `game` and the second as `pack`.
- When no entry has the name, it stops and lists the names that are installed.
- When two entries claim the name, it stops and names both distributions, before it imports either.
- When the entry loads something that is not a class, it stops. An entry whose module fails to import raises that module's own error.

The lookup returns the class, not an adapter. Each game connects in its own way, so how an adapter is built is the pack's choice, and the core has no rule for it. The run loop takes an adapter that is already built, and never builds or closes one. Whoever builds the adapter closes it, and whoever starts a game server stops it.

For Mindustry:

- **Building.** `MindustryAdapter.connect(port, host)` connects to the plugin on a server that is already running, and returns an adapter that owns the bridge. `MindustryAdapter(bridge)` builds one on a bridge the caller opened, as the tests do with a stand-in, and owns that bridge too.
- **Closing.** `close`, or the end of a `with` block, closes the bridge. The server keeps running. The launcher, or the test fixture, that started the server stops it.
- **Who connects and closes the bridge.** The adapter does. It owns the bridge from the moment it is built. Decision: the adapter, because only the adapter knows the largest step request it sends, and so the read timeout the bridge needs. Data: `MindustryAdapter.step` splits a count into requests of at most `MAX_STEP_TICKS` (1,000,000) ticks, in `adapter.py`, while `BridgeClient.connect` defaults to a 10 s read timeout, in `client.py`.
- **The read timeout for a step request.** `connect` sets 120 s, `STEP_READ_TIMEOUT_SECONDS`. Data: at the slowest of the 27 steps the benchmark timed, 40,211 ticks per second ([measured speed](mindustry-bridge.md#measured-speed)), a 1,000,000-tick request takes about 25 s, and about 14 s at the 72,000 ticks per second median. 120 s holds for any speed down to about 8,300 ticks per second, a fifth of the slowest timed step. The integration tests and the repeat check already connect with 120 s for the same request. Those steps ran with the wave timer off. The timeout still holds in a game as busy as the scripted agent's on Maze: the slowest of nine plays ran 14,269 ticks per second of its time in `step`, waits included, so at that game's average speed a 1,000,000-tick request takes about 70 s. A game slowed to below about 8,300 ticks per second by its units would time out on such a request.

## Scoring and comparing runs

Scoring is built, in `core/src/bulwark_core/scoring.py`, as [decision 0007](../decisions/0007-a-pack-declares-ranked-scores-and-runs-compare-on-outcome-then-scores.md) sets.

### The scorer

A pack passes `run_episode` a scorer, `scorer=`, beside its adapter. The scorer has two methods:

| Method | Behavior |
|---|---|
| `scores` | List the scores, most important first: each a name and a direction, `higher` or `lower` is better. The loop checks the list before `reset` |
| `score` | Turn one observation, in the pack's schema, into one number per score, in the list's order |

The loop scores once, when the run ends or stops, on the last observation it logged: the final observation when the ending step gave one, else the last one the agent saw. The scores go in the `end` entry of the event log, version 2, and in the loop's result. The core sees only names and numbers. The Mindustry pack's scorer, in `games/mindustry/adapter/src/bulwark_mindustry/scoring.py`, gives `waves_run`, the wave number minus 1, and `core_health`, the core's health or 0 with no core, both higher is better.

### Comparing two runs

`compare_runs(a, b)` reads two run folders and ranks them, the way a programming contest ranks teams on problems solved and only then on time:

1. On the outcome: a win, then no outcome, then a loss. A stopped run has no outcome.
2. On each score, in the pack's order. The first score whose values differ decides, by its direction.
3. If nothing differs, the runs tie.

The result names the better run, and what decided it: the outcome, a score by name, or a tie. It refuses two runs with a different game, map or list of scores, and a run whose log holds no scores: one that has no `end`, ended in an error, or wrote version 1 of the log.

To compare two run folders from a terminal:

```sh
uv run python -m bulwark_core.scoring runs/<a> runs/<b>
```

It prints one line for each run and one that names the better run, or a tie, and what decided it. When the runs cannot be compared, it prints the reason and exits 1.

## Grey areas, and where they sit for now

- A grid view of the map. Mindustry is a tile grid, and other games may be too. It stays in the Mindustry pack until a second grid game needs it.
- The socket and message framing. A second socket-based pack might share it. Until then it is pack code.
- Time units. The core counts steps and never seconds, because one step means different things in different games.
- Checking that an action is legal. Only the game knows its rules, so the pack checks and the core records the result.

## Related

- [Mindustry bridge](mindustry-bridge.md) describes the Mindustry pack's bridge.
- [Decision 0002](../decisions/0002-build-a-generic-core-with-per-game-packs.md) records why bulwark is split this way.
- [Decision 0003](../decisions/0003-a-uv-workspace-with-one-member-per-license-folder.md) records where each Python project file lives and how the run loop finds an adapter.
- [Decision 0004](../decisions/0004-a-json-run-record-and-a-json-lines-event-log.md) records the files each run writes under `runs/`: the run record, the event log, and their formats.
- [Decision 0006](../decisions/0006-an-ended-step-carries-the-final-observation-and-the-outcome.md) records why the step that ends an episode carries the final observation and the outcome.
- [Decision 0007](../decisions/0007-a-pack-declares-ranked-scores-and-runs-compare-on-outcome-then-scores.md) records how a pack declares its scores, event log version 2, and how two runs compare.
- [Decision 0012](../decisions/0012-the-run-record-holds-the-adapters-capabilities.md) records run record version 2, which holds the adapter's capabilities.
