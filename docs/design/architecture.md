---
type: explanation
status: active
created: 2026-11-10
---

# Architecture: the core and the game packs

This is the plan for how bulwark is split. Most of it is not built yet. The aim is one clear line between what every game can reuse and what belongs to a single game.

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
| [Run records](../decisions/0004-a-json-run-record-and-a-json-lines-event-log.md) | One record per run: game, pack version, map, seed, settings, code commit | Two runs can be compared because both record the same fields |
| [Event log](../decisions/0004-a-json-run-record-and-a-json-lines-event-log.md) | An append-only list of what happened at each step | Step 120: observation received, two actions sent, one refused |
| Scoring and outcome | The shape of a result and how two results compare | Outcome is win, loss or stopped, plus named scores |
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

The first Mindustry bridge proof tests this sketch, and the interface is fixed in code after that.

| Method | Planned behavior |
|---|---|
| `reset` | Start a new episode from a map, a seed and settings. Return the first observation |
| `observe` | Return the current observation, in the pack's schema |
| `act` | Send a list of actions. Return one result per action: accepted, refused, or refused with a reason |
| `step` | Advance the game by a number of steps, then return. A pack defines what one step is |
| `capabilities` | Report what the game supports, so the run loop picks the right mode |

The core treats observations and actions as data in the pack's schema. It records them, but it does not read inside them. Scoring is the one place the core sees game values, and only through the pack's score functions.

## Capabilities

Games differ in what they allow. A pack reports its game's capabilities, and the run loop adapts.

| Capability | What it means | Mindustry plan |
|---|---|---|
| Can pause | The game waits while the agent decides | Yes |
| Unthrottled | The game can run ticks back to back, with no wait for the next frame | Yes, on the headless server |
| Fixed step | Each step is the same length of game time | Yes, one step is one tick at 1/60 of a second |
| Observation kind | Full game state, or screen pixels only | Full state |
| Seeded | The same seed and actions give the same run | No, as measured. A run repeats exactly until the first wave's ground units start to walk, then can differ, because Mindustry's ground pathfinder runs on wall-clock time. The [bridge doc](mindustry-bridge.md#does-a-seeded-run-repeat) has the measurement |

A game that can pause runs in turns: observe, decide, act, step. A game that cannot pause runs in real time, and the agent acts while the game moves on. The core supports both, so it never assumes a game can pause.

## Grey areas, and where they sit for now

- A grid view of the map. Mindustry is a tile grid, and other games may be too. It stays in the Mindustry pack until a second grid game needs it.
- The socket and message framing. A second socket-based pack might share it. Until then it is pack code.
- Time units. The core counts steps and never seconds, because one step means different things in different games.
- Checking that an action is legal. Only the game knows its rules, so the pack checks and the core records the result.

## Related

- [Mindustry bridge](mindustry-bridge.md) describes the Mindustry pack's planned bridge.
- [Decision 0002](../decisions/0002-build-a-generic-core-with-per-game-packs.md) records why bulwark is split this way.
- [Decision 0003](../decisions/0003-a-uv-workspace-with-one-member-per-license-folder.md) records where each Python project file lives and how the run loop finds an adapter.
- [Decision 0004](../decisions/0004-a-json-run-record-and-a-json-lines-event-log.md) records the files each run writes under `runs/`: the run record, the event log, and their formats.
