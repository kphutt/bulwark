---
type: explanation
status: active
created: 2026-11-10
---

# Mindustry bridge: the plan

This is the planned bridge for the Mindustry game pack. So far the socket, its threads, the `hello` message, the time control behind `step`, `reset` and its seeding, the first part of `observe` and real construction through `place` are built, as the [protocol reference](../../games/mindustry/protocol.md) describes. The rest is a plan. Where this doc says "the bridge does" about a part that is not built, read "the bridge is planned to do".

## What the bridge is for

The bridge lets a Python agent play Mindustry through the core's adapter interface. It has two parts:

- A server plugin, written in Java, that runs inside the headless Mindustry server. It reads game state and applies commands.
- A Python adapter in the Mindustry pack. It provides the core interface and talks to the plugin over a local socket.

The plugin links Mindustry's classes, so the whole Mindustry pack is under GPL-3.0-or-later. [Decision 0001](../decisions/0001-license-by-folder-mit-core-and-per-game-packs.md) covers the license.

## Where the plugin runs

Mindustry server plugins are Java jars. Each one has a main class that extends Mindustry's plugin class, plus a `plugin.json` file. The server loads a plugin from its `config/mods` folder at startup. Anuke's [plugin template](https://github.com/Anuken/MindustryPluginTemplate) shows the layout.

Mindustry builds on JDK 17. The repo's `mise.toml` pins that JDK.

## Time control

The agent decides while the game waits, so a slow decision never costs the agent game time.

1. The game is paused between decisions.
2. A step command runs exactly N ticks, then pauses the game again.
3. The game uses a fixed timestep of 1/60 of a second per tick.
4. The headless server's wait between frames is removed while a step runs, so ticks run as fast as the machine allows.

The fixed timestep makes a tick the same length of game time on every machine. Removing the frame wait lets ticks run back to back. The bridge proof measures how many ticks run per second of wall-clock time.

This part is built, in the plugin's `Clock` class, and the [protocol reference](../../games/mindustry/protocol.md#step) has the `step` message. It rests on how Mindustry v160.8 and the Arc build it pins run a headless server:

- Arc's `HeadlessApplication.mainLoop` runs one frame at a time. It runs the posted tasks, then calls `update()` on every listener in order, then `MockGraphics.updateTime`, which sets the frame's delta time from the wall clock. Then it sleeps until the next 1/60 s mark, which its `renderInterval` field sets.
- `ServerLauncher.init` adds the listeners in this order: `AsyncCore.begin`, `Logic`, `NetServer`, `ServerControl`, `AsyncCore.end`. Plugins add theirs after.
- `Logic.update` advances the game only when the state is not `paused`. It adds `Core.graphics.getDeltaTime() * 60` to `GameState.tick`, and it runs `Time.update`, whose `Time.delta` comes from the same delta through the provider `ServerControl` sets.

So the clock does three things.

1. It replaces `Core.graphics` with a `MockGraphics` whose delta time is always 1/60 s. Every tick adds exactly 1 to `GameState.tick`, and `Time.delta` is exactly 1, however long the frame took. The frame count and frame rate still come from the app's own graphics, because `EntityGroup` and the server's `status` command read them.
2. It is the first listener of every frame, ahead of `AsyncCore.begin` and `Logic`. When a step has a tick left to run, it sets the state to `playing`, and otherwise to `paused`, whenever a map is loaded. It sets the same state again from a `Trigger.update` handler, because `Logic.update` fires that trigger before it checks the pause and `ServerControl`'s auto-pause sets the state there. So the game never runs a tick outside a step, whatever else unpaused it.
3. While a step runs, it sets `renderInterval` to 0, so the main loop runs frames back to back. It puts the 1/60 s wait back when the step ends, so a paused server does not spin a CPU core.

The bridge serves the step's reply at the end of the frame whose update ran the last tick, and pauses the game there, before any other code sees it running.

## Seeding

A run starts with the `reset` message, which loads a map by name, seeds the game's random sources, and replies with the first observation at tick 0. This part is built, in the plugin's `Reset` class, and the [protocol reference](../../games/mindustry/protocol.md#reset) has the message, the settings it takes, and the steps it runs.

Seeding is meant to make a run repeat: the same map, seed, settings and actions giving the same observations. Whether it does is measured separately, and the open question below stays open until it is. This section lists what that measurement starts from: every source of random numbers in Mindustry v160.8 and the Arc build it pins that can change the game, and what `reset` does with each. It was found by searching both codebases for every `Rand`, `java.util.Random`, `Math.random` and `ThreadLocalRandom`, and reading each use. Arc's `VoronoiNoise` also holds one, and Mindustry never calls it.

### Seeded or set by reset

| Source | Where | Why it matters |
|---|---|---|
| `Mathf.rand` | `arc.math.Mathf`, a public static `Rand` | Nearly every random draw in the game goes through it: `Mathf.random`, `Mathf.range`, `Mathf.chance`, `Vec2.rnd`, `Seq.random` and `Seq.shuffle`. That covers where a wave's units spawn (`WaveSpawner.spawnEnemies`), weapon spread and bullet speed (`Weapon.shoot`), weather (`Logic.updateWeather`), and a map's generation filters, which `GenerateFilter.randomize` draws from while the map loads. `Team`'s static setup reseeds it with an unseeded `Rand` when the class loads, and it keeps its place across maps, so it must be seeded at every reset |
| `GlobalVars.rand` | `mindustry.logic.GlobalVars`, a public static `Rand` | The `rand` operation of the logic processors, `LogicOp.rand` |
| `PhysicsWorld.rand` | `mindustry.async.PhysicsProcess.PhysicsWorld`, a private `Rand` in each of the four collision layers' worlds | When two units stand on exactly the same spot, the physics step pushes them apart in a random direction. The air units of a wave spawn stacked like that, because `WaveSpawner` spreads them by its `margin`, which is 0. The worlds are made at each map load, each with an unseeded `Rand` |
| Entity ids | `mindustry.entities.EntityGroup.lastId`, a private static counter | Ids are not random, but they keep counting across maps, and many draws are seeded from them: `Mathf.randomSeed(id)`, `FlyingAI`'s target choice when waves are off, and an air unit's drift in `UnitComp.update` |
| Lightning seeds | `mindustry.entities.Lightning.lastSeed`, a private static counter | Each bolt seeds its own path from it, and it keeps counting across maps |
| `Time.time` | `arc.util.Time`, set through `Time.setInternalTime` | Not random, but it keeps counting across maps, and timers and drift read it: `BuildingComp`'s heal and damage times, and an air unit's drift. It runs only while the game is unpaused, so after a reset it moves in step with the tick |

### Not random state: each use draws from a fixed seed

These generators are seeded again at every use, from a value the game state fixes, so they carry nothing from one use to the next and need no seed of their own.

- `Mathf.seedr`, the generator behind `Mathf.randomSeed`, seeded from its argument at every call. Its arguments are mostly entity ids and tile positions, which a reset makes repeatable.
- `Angles.rand`, for `Angles.randVectors` and `Angles.randLenVectors`.
- `Lightning.random`, seeded from `Lightning.lastSeed` at every bolt.
- `FlyingAI.rand`, seeded from the unit type's id and the wave number, or the unit's id when waves are off.
- `Pathfinder.EnemyCoreField.rand`, seeded from the wave number when waves are on. See below for when they are off.
- The world generators' `Rand`s, such as `SerpuloPlanetGenerator`'s `new Rand(sector.id)`, which run only for campaign sectors.

### Not reachable, or not seeded

- `Pathfinder.EnemyCoreField.rand` with waves off. With the `randomWaveAI` rule on and waves off, it is seeded from the tick plus the field's `hashCode()`, the JVM's identity hash, which differs between runs. No setting reaches it. `randomWaveAI` is off by default, and a map's rules can turn it on.
- Drawing only. `Fx.rand`, `Weather.rand`, `Liquid.rand`, `SeaBush.rand`, `BeamDrill.rand`, `RepairTurret.rand`, `SuppressionFieldAbility.rand`, `DrawBlock.rand`, `DrawTurret.rand`, `ParticleEffect.rand`, `TriangleEffect.rand`, and `EnvRenderers` draw pictures, and a headless server draws nothing. They change no game state.
- Not game state. `NetClient` and `Platform` fill ids and keys with `new Rand().nextBytes`, and the editor's wave dialog calls `Waves.generate` with `new Rand()`. None of them runs in a game on the server.

### Beyond random numbers

Seeding the random sources is not the whole of a repeatable run. These parts of v160.8 can still make two runs differ, and the repeat measurement is where they show up:

- The ground pathfinder, `Pathfinder`, builds its flow fields on its own thread, with a budget of wall-clock time per update (`Time.timeSinceNanos`) and a refresh by wall-clock milliseconds (`Time.millis`). How far a field has got by a given tick can depend on the machine's speed. `ControlPathfinder`, for units that players command, works the same way.
- The physics step runs each layer on its own thread, through `AsyncCore`. Each layer runs alone and the main thread waits for all of them, so the order of work within a frame is fixed, but this is threading the plugin does not control.
- Arc's `ObjectSet` and `ObjectMap` iterate in an order set by each key's hash. For a key with no `hashCode` of its own, that is the identity hash, which differs between runs.

## Messages

- Each message is a 4-byte, big-endian length prefix, then a JSON body in UTF-8.
- Requests and replies pair one to one, in order.
- An observation can include an optional compact map grid. It sends the tile map as one packed array instead of one JSON object per tile.

The [protocol reference](../../games/mindustry/protocol.md) is the wire contract: the framing, the request and reply envelope, the error reply, and a section for each message.

The framing is a pack choice, not a core one. The [architecture doc](architecture.md) explains that line.

## Threads

Mindustry's game state is safe to touch only on the game thread. The plugin keeps to that rule.

1. A listener thread accepts the socket connection and reads requests.
2. It puts each request on a request queue.
3. On each game update, the game thread drains the queue, runs each request, and puts the reply on a reply queue.
4. The listener thread sends replies back over the socket.

The listener thread never reads or changes game state.

This part is built. The listener thread owns every socket and is the only thread that writes to one. When it can answer a frame by itself, such as a body that is not JSON, it still puts an item on the request queue, with the reply already made. The game thread passes that item straight on to the reply queue. So every reply leaves in the order its frame came, whichever thread made it. The game thread drains the queue from an update hook that runs once per frame, so requests are served whether or not a map is loaded.

A request can take more than one frame. A `step` starts its ticks and returns work that the game thread checks once per frame until the last tick has run. Until then, the game thread serves no later request, from any connection. So replies still leave in order, and a request sent during a step sees the game as the step left it.

### When a handler fails

A handler runs on the game thread, inside the frame's update. If anything it throws got out of the bridge's update, Arc's main loop would pass it to Mindustry's crash handler and the server would stop. The request's reply, and every request still queued, would be lost. So the bridge catches what a handler throws, sorted like this:

| Thrown | What the bridge does |
|---|---|
| The handler's own refusal, such as bad params | Sends the error reply the handler chose |
| Any other exception, or any `Error` except the fatal ones below, such as a `StackOverflowError`, an `AssertionError` or a `LinkageError` from a mismatched game version | Logs it with its stack trace and sends a `-32603` internal error reply. If the request had started work that runs over several frames, such as a step, the bridge stops that work first |
| A `VirtualMachineError` other than `StackOverflowError`, such as `OutOfMemoryError` or `InternalError` | Rethrows it, so Mindustry's crash handler ends the server |

A `StackOverflowError` is a failure of that one request, not of the JVM. By the time the bridge catches it, the stack has unwound, so the game thread can go on. The other virtual machine errors say the JVM itself may be broken, and serving more requests on it would risk wrong answers, so the server stops. A handler that fails part way may have changed some game state before it threw, and the internal error reply does not undo that.

The listener thread follows the same rule for its own code: an unexpected exception while reading from, or writing to, one connection closes that connection only, and every other connection keeps working.

## Observation contents

The observation is rich from the first version, because an agent defending against waves needs to see them coming.

| Group | Contents |
|---|---|
| Units | Every unit: team, type, position, health |
| Waves | The current wave number, time to the next wave, and the enemies in each coming wave |
| Enemy paths | The routes ground enemies take toward the core |
| Buildings | Every building: type, position, rotation, health, team |
| Resources | The items in the core, by type and amount |
| Core | The core's health and position |
| Map grid | Optional: floor, ore and wall for each tile |

The core, resources, buildings, units and waves are built, in the plugin's `Observation` class. The waves include the enemies in each of the next 10 waves. The buildings are read from the map's tiles, so every building is listed, including a wall, whose block never updates, and an idle conveyor, which the game stops updating while it has nothing to do. The [protocol reference](../../games/mindustry/protocol.md#observe) has the `observe` message, its units of measure, where in Mindustry each value comes from, and how big a reply can get. The enemy paths and the map grid are still a plan.

## How construction works

Construction is real, not instant. An agent's "place a turret" command asks the game to build it under its normal rules. The build costs resources and takes game time, and the observation reports its progress. A plan the game refuses, such as one the core cannot afford, comes back as a refused action with a reason.

A strategy tested with instant building could fail in the real game, where building takes time and resources. Real construction rules that out.

This part is built, in the plugin's `Construction` class, and the [protocol reference](../../games/mindustry/protocol.md#place) has the `place` message.

### Who builds on a server with no player

In Mindustry only a unit builds, and a headless server with no player has no unit for the agent's team. So the plugin makes one builder unit for the team and gives it the agent's plans. This rests on Mindustry v160.8's source:

- `ConstructBlock.ConstructBuild.construct` is the one method that moves a construction site's progress and takes its items from the core. Its only caller is `BuilderComp.updateBuildLogic`, part of every unit's update, which works through that unit's queue of build plans. `construct` takes the unit as its builder and reads its team, so a build cannot run without one.
- `CoreBlock.playerSpawn` makes a unit at the core only for a player, and `UnitComp.update` removes a unit spawned by the core once no player controls it. With no player connected, the agent's team has no unit.
- The game's own build AI does not take orders. `Logic.update` runs a team's `BaseBuilderAI` only when that team's rules turn on `buildAi`, and it picks its own blocks to plan. A core unit such as `alpha`, `beta` or `gamma` gets `BuilderAI` from its `UnitType.controller` only when `Team.isAI()` is true, which it never is for the rules' default team, the team the agent plays.
- `Build.beginPlace` only starts a site, and `ConstructBlock.constructFinish` finishes one at once. Calling them straight would skip the cost and the time, so the plugin never does.

So the builder is the unit a player would get: one of the core block's `CoreBlock.unitType`, such as `beta` for `core-foundation`, made at the core the way `CoreBlock.playerSpawn` makes one, except that it is not marked as spawned by the core, so the game keeps it with no player. Its controller is the game's own `BuilderAI`, which flies the unit to the first plan in its queue and holds it in range while `BuilderComp` builds. The plugin sets `onlyAssist`, so the builder never rebuilds the team's broken blocks on its own and builds only what the agent placed. The game's rules then apply as they do for a player's unit: the build speed, the build range, the cost and where a block may go. The plugin makes a new builder when the old one has died, as a player gets a new unit from the core.

Two things differ from a player. The plugin refuses a plan when the core cannot pay what it still needs at the moment it is placed, the whole cost for a new site, where the game would start it and wait for the items. And the builder shoots at enemies in range when it has nothing to build, as `BuilderAI` does, where a player's unit shoots only when the player aims.

## Capabilities it reports

| Capability | Value |
|---|---|
| Can pause | Yes |
| Unthrottled | Yes |
| Fixed step | Yes, one tick |
| Observation kind | Full state |
| Seeded | Unknown until measured |

## The first proof

The first milestone proves the bridge end to end, before anything else is built on it.

1. One wave's full state comes out of the server as an observation.
2. One turret is placed by a command, and the game builds it.
3. A speed test reports game ticks per second of wall-clock time.

## Measured speed

With the frame wait removed, the headless server ran about 46,000 game ticks per second of wall-clock time. That is the median of 9 runs of 10,000 ticks each, on the built-in map Fork, after a 2,000-tick warm-up step. The nine runs ranged from 27,000 to 49,000. The machine had an AMD Ryzen 7 7800X3D 8-Core Processor with 16 logical cores, and ran Windows 11 (10.0.26300). One tick is 1/60 of a second of game time, so this is about 770 times real time. Reproduce it with `mise exec -- uv run python -m bulwark_mindustry.benchmark`. The run added no units or buildings, and the map ran in survival mode with its default wave timer, so enemy waves may have spawned during a run. A busier map will probably be slower.

## Open questions

- Whether the same seed and the same actions give the same run.
