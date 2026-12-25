---
type: explanation
status: active
created: 2026-11-10
---

# Mindustry bridge

This is the bridge for the Mindustry game pack. The plugin and the Python adapter are built, and the [protocol reference](../../games/mindustry/protocol.md) describes every message the plugin answers. One part of the observation is still a plan: the enemy paths, which [Observation contents](#observation-contents) covers.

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

Seeding is meant to make a run repeat: the same map, seed, settings and actions giving the same observations. In the runs measured with the plugin as it is now, it does. It took six fixes, and [Does a seeded run repeat](#does-a-seeded-run-repeat) has the measurements, the causes and the fixes. [What a run can rely on](#what-a-run-can-rely-on) has the limits. This section lists what the measurements started from: every source of random numbers in Mindustry v160.8 and the Arc build it pins that can change the game, and what `reset` does with each. It was found by searching both codebases for every `Rand`, `java.util.Random`, `Math.random` and `ThreadLocalRandom`, and reading each use. Arc's `VoronoiNoise` also holds one, and Mindustry never calls it.

### Seeded or set by reset

| Source | Where | Why it matters |
|---|---|---|
| `Mathf.rand` | `arc.math.Mathf`, a public static `Rand` | Nearly every random draw in the game goes through it: `Mathf.random`, `Mathf.range`, `Mathf.chance`, `Vec2.rnd`, `Seq.random` and `Seq.shuffle`. That covers where a wave's units spawn (`WaveSpawner.spawnEnemies`), weapon spread and bullet speed (`Weapon.shoot`), weather (`Logic.updateWeather`), and a map's generation filters, which `GenerateFilter.randomize` draws from while the map loads. `Team`'s static setup reseeds it with an unseeded `Rand` when the class loads, and it keeps its place across maps, so it must be seeded at every reset |
| `GlobalVars.rand` | `mindustry.logic.GlobalVars`, a public static `Rand` | The `rand` operation of the logic processors, `LogicOp.rand` |
| `PhysicsWorld.rand` | `mindustry.async.PhysicsProcess.PhysicsWorld`, a private `Rand` in each of the four collision layers' worlds | When two units stand on exactly the same spot, the physics step pushes them apart in a random direction. The air units of a wave spawn stacked like that, because `WaveSpawner` spreads them by its `margin`, which is 0. The worlds are made at each map load, each with an unseeded `Rand` |
| Entity ids | `mindustry.entities.EntityGroup.lastId`, a private static counter | Ids are not random, but they keep counting across maps, and many draws are seeded from them: `Mathf.randomSeed(id)`, `FlyingAI`'s target choice when waves are off, and an air unit's drift in `UnitComp.update` |
| Lightning seeds | `mindustry.entities.Lightning.lastSeed`, a private static counter | Each bolt seeds its own path from it, and it keeps counting across maps |
| `Time.time` | `arc.util.Time`, set through `Time.setInternalTime` | Not random, but it keeps counting across maps, and timers and drift read it: `BuildingComp`'s heal and damage times, and an air unit's drift. It runs only while the game is unpaused, so after a reset it moves in step with the tick |
| The entity pools | `arc.util.pooling.Pools.typePools`, and `mindustry.gen.Groups.freeQueue`, both private and static | Not random, but they outlive a map. A pooled entity, such as a bullet, takes a new entity id each time it goes back to its pool, so the pools' contents moved every later id. A reset empties them. See [A third finding](#a-third-finding-what-the-server-ran-before) |
| New units' physics bodies | `mindustry.async.PhysicsProcess.pendingAdds`, a private list | Not random, but it outlives a map. A unit's body waits there for the next tick, and `PhysicsProcess.reset` does not clear it, so a unit added just before a reset pushed the next map's units. A reset clears it. See the end of [A fourth finding](#a-fourth-finding-the-order-of-a-buildings-neighbours) |
| Waiting heals | `mindustry.world.blocks.defense.RegenProjector.mendMap`, a private static map | Not random, but it outlives a map. With two or more regen projectors, the last tick's heals wait there, by tile, for the next one. A reset clears it. See [A fifth finding](#a-fifth-finding-heals-that-waited-for-the-next-game) |
| The place sound's time | `mindustry.world.blocks.ConstructBlock.lastPlayed`, a private static wall-clock time | Not random, but a finished build draws from `Mathf.rand` for the sound's pitch depending on the wall-clock time since the last one. A reset sets it so the sound never plays. Same section |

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

- The ground pathfinder, `Pathfinder`, builds its flow fields on its own thread, with a budget of wall-clock time per update (`Time.timeSinceNanos`) and a refresh by wall-clock milliseconds (`Time.millis`). How far a field has got by a given tick can depend on the machine's speed. The plugin now runs that work on the game thread, on tick counts: see [The fix](#the-fix-flow-fields-on-game-time). `ControlPathfinder`, for units that players command, works the same way, and the plugin leaves it alone, because no wave unit uses it.
- A finished build plays its place sound, even on a headless server, and the sound's pitch draws from `Mathf.rand` or not depending on how much wall-clock time has passed since the last finished build, on any map. A reset now turns the sound off. See [A third finding](#a-third-finding-what-the-server-ran-before).
- The pools of reused entities, such as bullets, outlive a map, and a pooled entity takes a new id each time it goes back to its pool. So the ids of a new map's entities depended on the fights of the old one. A reset now empties the pools. See the same section.
- New units' physics bodies wait in a list that the game's own reset does not clear, so a unit added just before a reset pushed the next game's units. A reset now clears the list. See the end of [A fourth finding](#a-fourth-finding-the-order-of-a-buildings-neighbours).
- Two or more regen projectors leave heals for the next tick in `RegenProjector.mendMap`, which the game's own reset does not clear, so the next game's buildings on the same tiles got them. A reset now clears it. See [A fifth finding](#a-fifth-finding-heals-that-waited-for-the-next-game).
- The physics step runs each layer on its own thread, through `AsyncCore`. Each layer runs alone and the main thread waits for all of them, so the order of work within a frame is fixed, but this is threading the plugin does not control.
- Arc's `ObjectSet` and `ObjectMap` iterate in an order set by each key's hash. For a key with no `hashCode` of its own, that is the identity hash, which differs between runs. The game listed each building's neighbours in that order, and the plugin now fixes it. See [A fourth finding](#a-fourth-finding-the-order-of-a-buildings-neighbours).

The first measurement below found the first of these at work, a scripted run on Maze later found the second and third, a run with drills and belts found the hash order, and reading the bytecode led to the waiting heals. No measurement has seen a sign of the physics threads.

### Does a seeded run repeat

Yes, in the runs measured with the six fixes below. Two runs with the same map, seed and actions gave the same observations, byte for byte, at every step, on one server or on two. The runs measured are few: [What a run can rely on](#what-a-run-can-rely-on) lists them. The third and fourth findings each came from a kind of run that no one had measured before, so a kind of run not listed there may still differ.

Before the first fix, no run repeated past its first wave. Two runs gave the same observations until shortly after the first wave spawned. Then the wave's ground units could walk differently in each run, and from there on the runs differed. The rest of this part, up to the fix, is that first measurement and its cause.

The measurement is `python -m bulwark_mindustry.repeat`, run with the pinned JDK on PATH. Each run is a `reset` on Fork in survival mode, then four `place` messages at fixed ticks, then steps of 30 ticks to tick 45,000, with an `observe` after every step. The places build two mechanical drills on the copper ore beside the core, each feeding copper to a duo next to it, so the duos have ammunition. Fork's first wave spawns at tick 14,400 and another every 7,200 ticks, so five waves spawn within a run. Their daggers walk from Fork's two spawn points to the core, and the duos and the builder shoot them. The script compares each step by a SHA-256 of the observation, written out again with its members in order and no spaces, after the `episode` member is dropped, since it counts the maps one server has loaded and so differs between runs, and by the replies to the places sent before it. For each pair of runs it prints the first step that differs, and each differing field with its value in both runs.

The script starts two servers, one after the other. On each one it does two runs of each of the seeds 1, 2 and 3. It compares the two runs of a seed on the same server, and each run with the run in the same place on the other server. That makes 6 pairs in one process and 6 pairs across two processes. It was run three times, on the machine under [Measured speed](#measured-speed), for 36 pairs in all.

| Pairs | Repeated to the end | First step that differs |
|---|---|---|
| Two runs on one server: 18 | 0 | Between tick 14,460 and tick 18,900 |
| Two runs on two servers: 18 | 0 | Between tick 14,460 and tick 18,870 |

In every pair, every step before that one is the same. At that step, exactly four fields differ: the `x` and `y` of the two daggers of wave 1, one from each spawn point, by up to about 1.7 tiles. The core, its items, every building, the builder and the wave timer are the same. Two runs on one server differ in the same way as two runs on two servers. In a shorter trial, of 30,000 ticks, one pair of runs on one server did repeat at every step. So whether two runs differ, and when, is down to timing, not to the seed.

#### The cause: the ground flow field is built on wall-clock time

Ground units of the wave team walk to the core along a flow field that the game's `Pathfinder` builds. In these runs the field did not exist when the map loaded: a console probe 30 ticks after a reset found it with no weights yet. The first dagger that asks for it makes it, through `Pathfinder.getField`, and the work goes to the `Pathfinder` thread. Until that thread has set the field up, `Pathfinder.getTargetTile` hands each unit back its own tile, so the unit does not move along the path. While the thread is still filling the field in, units follow the part-built weights.

The thread follows wall-clock time, not game time:

1. It wakes every 16 ms of wall-clock time, `1000 / updateFPS`.
2. It does work only if the game is playing at that moment. Between steps the bridge holds the game paused. A step of 30 ticks takes about 0.4 ms at the [measured speed](#measured-speed), and the paused server waits up to a frame, about 16 ms, before it serves each request, so most wake-ups find the game paused.
3. When it works, it spends at most 8 ms on each field, `maxUpdate`, checked against `Time.nanos`.

So the tick at which the field is ready depends on when the thread's wake-ups happen to land inside a step. The daggers start along the path at a different tick in each run, and their positions differ from there. This is the first of the three sources under [Beyond random numbers](#beyond-random-numbers).

A control run confirms it. The same 12 pairs as one measurement, the same seeds, actions and servers, were run with one change: right after each reset, before the first step, a console command asked for the field, so the thread had finished it long before wave 1 arrived. Every pair then had the same observation at every step both runs had. That held through up to 45,000 ticks and five waves, with the duos firing, buildings destroyed, and, for seeds 2 and 3, the core lost. So in these runs nothing else made two runs differ: not the physics threads, not the hash order, and not anything a server keeps between runs. That does not show that they never will, and the hash order later did, in runs with drills and belts: see [A fourth finding](#a-fourth-finding-the-order-of-a-buildings-neighbours).

The field made early is only a test, not a fix. `Pathfinder` rebuilds its fields on the same thread whenever a tile changes, such as when a block is built or destroyed, and it starts that rebuild at most once every 100 ms of wall-clock time, `refreshIntervalMs`, checked against `Time.millis`. Until a rebuild ends, units follow the last finished field. A building that falls while ground units are walking can still make two runs differ. The control runs did not show that, but nothing rules it out. A real fix builds every field on the game thread, in full, at a set point in each tick, and replaces the two wall-clock checks with tick counts. The next section is that fix.

#### The fix: flow fields on game time

The plugin's `Pathing` class, in `games/mindustry/plugin/src/main/java/bulwark/mindustry/Pathing.java`, takes the pathfinder's work over. It reaches the private parts of `Pathfinder` by reflection. What it does rests on these parts of Mindustry v160.8's `mindustry.ai.Pathfinder`:

- The thread's loop, `Pathfinder.run`, does one pass at a time: while the game is playing, it runs its task queue, `queue`, then for each field in `threadList` it starts a rebuild of a field that is `dirty` and has an empty `frontier`, through `updateTargets`, and works on the field through `updateFrontier`, with the 8 ms budget. Then it sleeps for 16 ms. `updateFrontier` takes the budget as a parameter, and a budget of -1 means no limit: `preloadPath` already uses it to build a field in full on the game thread. When the sleep is interrupted, the loop ends.
- `getField` sets a new field up by posting `registerPath` to that queue, so the thread sets it up on its next pass.
- A changed tile sets `needsRefresh`, through `updateTile`. A `Trigger.afterGameUpdate` handler that the pathfinder adds when it is made then finds each field's targets again and posts a task that marks every field dirty, but only when `Time.millis()` minus `lastRefreshTime` is at least 100.
- Each `WorldLoadEvent` stops the old thread and starts a new one, through `start`.

So the plugin does three things:

1. After every map load, it interrupts the thread that the load started and waits for it to end. The thread sleeps after each pass, so once it has ended, none of its passes can overlap the game thread's work. The server runs its start-up commands, such as `host`, only after every plugin has started, so the plugin sees every map load.
2. It sets `lastRefreshTime` to the largest long, so `Time.millis()` minus it is negative, and the game's own refresh never runs.
3. At the end of every tick, from its own `Trigger.afterGameUpdate` handler, it does the refresh if a tile has changed and at least 6 ticks have passed since the last refresh, the game's 100 ms at 60 ticks a second. Then it does one pass of the thread's loop, with a budget of -1. Arc runs handlers in the order they were added, and `Vars.init` makes the pathfinder before any plugin starts, so the game's handler always runs before the plugin's in a tick.

A field that a unit asks for during a tick is set up and built in full at the end of that tick, so units walk along it from the next tick on, on any machine. While a field is not ready, `getTargetTile` still hands a unit back its own tile, so the unit waits for exactly one tick. A rebuild after a tile change also ends in the tick it starts, where the game's thread could take several frames.

It leaves two parts alone. `ControlPathfinder`, for units a player commands, has its own thread and wall-clock checks, but no wave unit uses it. And `getTargetTile` refreshes a field with a positive `refreshRate` on wall-clock time, but no field that `getField` makes in v160.8 has one: its only kind, `EnemyCoreField`, has a `refreshRate` of 0. The core's `PositionTarget` has a `refreshRate` of 900, but only a mod or a script makes one.

If a Mindustry build lacks one of the fields or methods `Pathing` reaches, the plugin logs why, and every `reset` is refused with a `-32603` error reply, as for a random source it cannot reach.

#### After the fix

The same measurement, `python -m bulwark_mindustry.repeat` with its defaults, was run again with the fix in place, on the same machine: two servers, one after the other, two runs of each of the seeds 1, 2 and 3 on each, so 6 pairs in one process and 6 pairs across two processes. The script now counts a game over as the end of a run. A run whose core falls stops at the tick the game ended in, with that step's observation as its last, and two runs repeat only if they end in the same game over at the same step.

| Pairs | Repeated to the end | First step that differs |
|---|---|---|
| Two runs on one server: 6 | 6 | None |
| Two runs on two servers: 6 | 6 | None |

| Seed | Steps compared | How each run ended |
|---|---|---|
| 1 | 1,501, to tick 45,000 | Five waves spawned, up to 10 enemies at once, and the core, both drills and the duos still stood |
| 2 | 1,164, to tick 34,876 | The core fell at tick 34,876, in wave 3, and the game ended, won by `crux` |
| 3 | 1,053, to tick 31,539 | The core fell at tick 31,539, in wave 3, and the game ended, won by `crux` |

Every run of a seed ended at the same tick, on one server or on two. The script's last line was `every pair repeats`.

The integration test `test_two_runs_of_one_seed_match_at_every_step_through_five_waves`, in `test_repeat_integration.py`, runs the same check on every run of the integration tests: two runs of seed 1 on one server, in steps of 60 ticks, must match at every step through five waves. The tests in `test_pathing_integration.py` check the parts of the fix one by one: that no pathfinder thread is left after a reset, that a field asked for between two ticks is complete after the next tick, on Fork and on the largest built-in map, that a tile change rebuilds the fields, finds their targets again, and waits 6 ticks after the last rebuild, and that a field set up in the tick of a rebuild comes out the same as one set up a tick later, as it does on the game's own thread.

#### A second finding: the next map after a game over

When the core falls, the server's own game over handler, `ServerControl.gameOverListener`, loads the next map after `roundExtraTime` seconds of wall-clock time, 12 by default. The game keeps running in its game over state until then. In the control runs, the observations of seeds 2 and 3 stayed the same after the core fell, but each run stopped at a different tick, when that timer fired. If the timer fires during a step, the step ends with the `-32001` map ended error. If it fires between two steps, the next step runs on the new map with no error at all, and the only sign is that its `tick` starts again near 0. The script checks each step's tick and ends the run there. An agent that steps on after its core falls needs the same check, until the bridge stops the server from changing maps by itself.

Since then, the step reply says when the game is over, and a step stops at the tick the game ended in, as the protocol reference's [When the game ends](../../games/mindustry/protocol.md#when-the-game-ends) sets out. So a run ends at the game over, at a tick that does not depend on the timer. And the plugin now turns the timer off: it sets `ServerControl.gameOverListener` to null when it starts, which the server's own `GameOverEvent` handler skips. That listener is the only caller of `ServerControl.play`, the method that schedules the next map, so the map stays loaded after a game over until the next `reset`.

#### A third finding: what the server ran before

The recorded-run proof found two scripted runs that did not repeat. Each was a run of `ScriptedAgent` on Maze at seed 0, through the core loop, with 600 ticks per decision, and both sent the same actions. They gave the same observations until tick 14,400, where wave 1's dagger stood about 2 world units apart. Which runs differed depended on what the server had run before: the first scripted run on a fresh server differed from every later one, and the later ones repeated each other. A run that sent no actions always repeated, and so did the scripted agent at 60 ticks per decision.

To find why, a debug build of the plugin, never committed, logged at the end of every tick the state of `Mathf.rand`, the next entity id, and a hash of every unit's id, position and rotation, plus the caller of every draw from `Mathf.rand`. Three scripted runs to tick 60,000 on one server reproduced the finding: runs 2 and 3 matched each other at every step, and run 1, the server's first, differed from both at tick 14,400. The logs found two causes.

**The place sound draws on wall-clock time.** The logs of runs 1 and 2 first differ at tick 145, when the agent's first wall finishes: in run 1 alone, `Mathf.rand` moves, drawn by `ConstructBlock.calcPitch`. In v160.8, `ConstructBlock.constructFinish` plays the block's place sound whenever `shouldPlay` finds 32 ms of wall-clock time since the last sound, with no check for a headless server. `calcPitch` then picks the pitch. If less than 480 ms of wall-clock time have passed since the last finished build, it counts up a step and draws nothing. Otherwise it draws `Mathf.random(0.7f, 1.3f)` from the shared generator. Both times are static fields, so they outlive a reset. On a fresh server the last build was never, so the first build drew. A run that started right after another, whose last build finished near its end, did not draw. One draw more or less moved every later draw, and the first draw that shows in an observation is where wave 1's units spawn, at a random offset from the spawn point, at tick 14,400. A run that builds nothing never reaches the sound. The runs at 60 ticks per decision take more wall-clock time per tick, so their builds are likely to land more than 480 ms apart and draw alike, but that was not measured. Either way, whether they draw is down to timing.

**The entity pools outlive a map.** With the sound fixed, the observations of every run matched, but the logs still differed: from tick 1, the next entity id was 3 in the server's first run and 6 in the runs after a full game. A debugger watch on `EntityGroup.lastId` caught the three extra ids: `Groups.updatePooling`, at the start of the new map's first tick, returned three bullets to their pool, and `Bullet.reset` takes a new id each time. `Logic.reset` runs `Groups.clear`, which empties the entity groups but not `Groups.freeQueue`, so the bullets removed in the old map's last tick went back to their pool in the new map. The pools also keep their entities across maps, and a pooled entity takes an id when it is made and again each time it goes back, while one taken from a pool takes none. So how many ids the game had used by a given tick depended on the fights of earlier maps. On Maze, the ids moved together and no observation showed it, but ids feed the game: an air unit drifts by its id, and `Mathf.randomSeed` draws from it.

**The fix.** At every reset, before the map loads, the plugin now does two more things, in `Reset.Seeds`:

- It sets `ConstructBlock.lastPlayed` to the largest long, so the time since it is always negative, `shouldPlay` is never true, and nothing sets the time again. The place sound never plays, so a finished build never draws. A headless server plays no sound, so nothing else changes.
- It empties `Groups.freeQueue` and every pool that `Pools` keeps, as on a fresh server, before it sets the next entity id to 0.

If this Mindustry build lacks one of those fields, the plugin refuses every reset, as it does for the other fields `Reset.Seeds` reaches.

**After the fix.** The measurement started two fresh servers, one after the other, and on each ran the scripted agent on Maze at seed 0, 600 ticks per decision, to its loss six times. Other runs and pauses came between them, in this order: scripted, scripted, a pause of 1 s, scripted, a run of Maze with no actions, scripted, a run of Debris Field with no actions, scripted, a run of Fork with no actions, a pause of 1 s, scripted. Each run was compared step by step, by a SHA-256 of each observation and of the results of the actions sent before it. Each scripted run ended in a loss after 109 decisions, at tick 65,400.

| Code | Pairs of scripted runs | Matched at every step | First step that differs |
|---|---|---|---|
| Before the fix | 66 | 46 | Tick 14,400, in all 20 that differ |
| With the fix | 66 | 66 | None |

Before the fix, the second run on each server differed from the other ten, which all matched each other. The two second runs matched each other too.

`python -m bulwark_mindustry.repeat` with its defaults, run again with the fix, printed `every pair repeats`: 6 pairs in one process and 6 across two. A finished build no longer draws, so some runs take another path than the one [After the fix](#after-the-fix) recorded. Seed 2 now ends at tick 35,351, after 1,180 steps, not at tick 34,876. Seeds 1 and 3 end as that table says. With the fix, the debug build's log of `Mathf.rand`, the next entity id and every unit was the same at every tick in four scripted runs to the loss on one server, the first run on the fresh server included.

The integration tests in `test_history_integration.py` each start a server of their own. One runs the scripted agent on Maze to its loss three times: first on the fresh server, then at once, then after a pause of a second. The other runs Debris Field with no actions on the fresh server, then the scripted agent on Maze, then Debris Field again. Every run must match the first at every step.

#### A fourth finding: the order of a building's neighbours

A run with drills, belts and routers did not repeat. Two runs of one seed and one list of actions gave different logs, on one server or on two. Every measurement above had missed it, because no belt or router in those runs carried an item.

The smallest case found is one mechanical drill beside a belt on Fork at seed 0, at (152, 38), touching two of the belt's tiles, (154, 38) and (154, 39). In 10 runs to tick 3,600, observed every 30 ticks, two logs came out. They first differ at tick 870, in one field, the core's `copper`: 166 in one and 167 in the other.

**The cause.** `Building.proximity` lists the buildings that touch a building, and the game takes turns through it. A drill hands each item to the next neighbour that accepts it, in `dump` and `offload`, and a router does the same. `Building.updateProximity` fills the list. It walks the building's edge tiles in a fixed order, but it collects the neighbours in a shared `ObjectSet`, `Building.tmpTiles`, and then copies the set into the list. On the way it adds the building to the end of each neighbour's own list, if it is not there yet. `Building` has no `hashCode` of its own, so the set iterates by the JVM's identity hash, which differs from run to run. `Building.removeFromProximity` goes through the same set to take a building out of its neighbours' lists. `Tile.changeBuild` and `Tile.setTeams` share a second set of the same kind, `Tile.tileSet`, which sets the order in which they update the buildings around a changed tile or a change of team.

The 10 runs of the one drill split exactly by that list: the 4 runs whose drill listed (154, 38) first gave one log, and the 6 whose drill listed (154, 39) first gave the other.

To test the cause, a debug plugin, never committed, could swap both sets for ones with a chosen order, on one server. "Order added" goes through each set in the order its entries were added, which was the first fix tried, "reversed" goes through it backwards, and "hash put back" is the game's own set again. The numbers are the runs that differed from the first run of their group:

| Layout on Fork | The game as it is | Order added | Reversed | Hash put back |
|---|---|---|---|---|
| One drill touching two belt tiles | 6 of 9 | 0 of 18 | 0 of 9 | 6 of 9 |
| Four drills on belts that merge | 9 of 9 | 0 of 18 | 0 of 9 | 8 of 9 |
| One drill touching one belt tile | 0 of 9 | 0 of 18 | 0 of 9 | 0 of 9 |
| A router that feeds two duos | 0 of 9 | 0 of 18 | 0 of 9 | 0 of 9 |
| One belt with no drill | 0 of 9 | 0 of 18 | 0 of 9 | 0 of 9 |
| Three larger bases of drills, belts and duos | 12 of 15 | 0 of 30 | 0 of 15 | 6 of 6 |

So both fixed orders made these runs repeat, and the hash order made them differ. The order added was measured before and after the hash order, in the same process. The last three small layouts repeated in every run, whatever the order.

**The fix.** The game keeps its two sets. An `ObjectSet` makes two iterators, keeps them in private fields, `iterator1` and `iterator2`, and hands them out in turn. When the plugin starts, its `Proximity` class puts two of its own there, in both sets. They go through the same buildings by position: west to east, then south to north. So `updateProximity` lists a building's neighbours by position when the building is built, and a neighbour built later adds itself at the end, as it always did. The order comes from where things were built and in what order, and the same actions give the same order. The fix also sets the order in which neighbours are told of a change, lose a building that is removed, and update after a change of team. The sets hold the same buildings as before, and no other code in v160.8 uses them, which comes from reading the bytecode, so no rule changes. For the one drill with two belt tiles, 12 runs without the fix gave two different logs, 10 of one and 2 of the other. All 4 runs with the fix gave the second of those two.

Three of the four fields are private to the game and its library, all but `Building.tmpTiles`, so the class reaches them by reflection. It writes only the iterator fields, which are not `final`. If a field is missing or has another type, or a set does not use the new iterators, the plugin logs why and refuses every reset. `test_proximity_refusal_integration.py` checks each case on a copy of the plugin's source with one line changed. [Decision 0014](../decisions/0014-the-plugin-fixes-the-order-of-a-buildings-neighbours.md) compares this fix with four others, on the same tests.

**After the fix.** The test in `test_belts_integration.py` records a run on Fork at seed 0, to tick 24,000: four drills that each touch two belt tiles, two belts that merge, and two routers that each feed two duos, with waves 1 and 2. It replays the log on the same server at once, again after a scripted run on Maze to the loss, and again on a second, fresh server. All three replays must match.

| Plugin | Test runs that passed | Replays that matched |
|---|---|---|
| Before the fix | 0 of 10 | 1 of 30 |
| With the fix | 10 of 10 | 30 of 30 |

A second test builds the same drills and belts three times on one server and twice on a fresh one, and requires every building to list the same neighbours in the same order each time. It compares positions, not ids. It passed 10 of 10 times with the fix, and failed 3 of 3 times without it.

A sandbox layout has one small group each of a sorter, an inverted sorter, an overflow gate, an underflow gate, a junction with a router, a bridge conveyor, unloaders, a graphite press, a distributor, power, a pack of batteries, solar panels and menders, liquids, a plastanium conveyor and a mass driver. It was built, partly removed, rebuilt, given to another team and given back, 5 times on one server and 3 on another. With the fix, all 8 plays had the same neighbours in the same order, the same power graphs in the same order, the same stored power and the same contents in every building, after each of the five stages. Without it, all 7 later plays differed from the first. Which buildings were neighbours was the same with the fix as in the first play without it. No enemy came in these plays.

**A longer run repeats on a fresh server.** One longer run was planned before any result was seen: 261 blocks on Fork at seed 0, with drills, merging belts, routers, duos, a press, generators, batteries, arcs and menders. An agent builds it in order, 300 ticks per decision, as copper and lead allow. It was recorded three times, each on its own fresh server, and each recording was replayed at once and on another fresh server. All 6 replays matched, and the three recordings were the same. The core was lost at tick 70,200, after 8 waves. The agent never got far enough to build a press or any power block, so this covers belts, drills, routers, duos and walls, not power or a big factory.

**A game that was reset before its next tick changed the next one.** The first recording of that run was made on a server that had just built the same plan in a sandbox game, and was then reset before any tick had run. It did not match its replays. Three more made the same way did not either: 0 of 6 replays matched, and each first differed at tick 300, in the position of the player's own unit. When a unit is added, the game puts its physics body in a private list, `PhysicsProcess.pendingAdds`, and the start of the next tick empties it. Neither the game's reset nor, until the fix below, the plugin's cleared that list. So the old builder's body joined the new game's first tick on top of the new builder, and the physics pushed the new one away. Sandbox mode is not what matters: after one block placed in survival and a reset with no tick, the state of the game showed the same leftover body. When 300 ticks ran after the builds, the next game was not changed. The fix for the neighbours neither causes this nor cures it.

It can happen in normal play too. An idle game on Fork at seed 0 was stopped at tick 14,400, the tick that spawns the first wave. In the next game, the wave's units were in other places from tick 14,402. Stopping at tick 14,399, 14,401 or 14,402 changed nothing, in one comparison each.

**The fix.** At every reset, before the map loads, the plugin now also clears `PhysicsProcess.pendingAdds`. Every unit in it belongs to the old map. If the field is missing or has another type, every reset is refused.

| Plugin | Runs of the three reset tests that passed | Replays that matched, recorded after a reset with no tick |
|---|---|---|
| Before this fix | 0 of 9 | 0 of 6 |
| With this fix | 9 of 9 | 6 of 6 |

The three tests are in `test_reset_integration.py`: one block placed with no tick after it, in survival and in sandbox mode, and an idle game stopped on the tick that spawns the first wave. Each ran three times with each plugin. The replays are of the longer run above, recorded three times after the same sandbox game and a reset with no tick. All three recordings were also the same as one made on a fresh server, to the core's loss at tick 70,200. `test_reset_refusal_integration.py` checks that a missing field, or one of another type, refuses every reset.

**Results that had already repeated do not change.** The scripted agent on Maze at seed 0, 600 ticks per decision, ends at tick 73,160 in wave 10 with the plugin before this fix and with it, and all 122 decisions match. `python -m bulwark_mindustry.repeat`'s runs of seeds 1, 2 and 3 also match step for step across the two plugins. A run with drills and belts can differ from one recorded before the fix, since the unmodified game gave more than one log for the same actions.

**What was searched.** The fix acts where the list is filled, so it covers every block that reads it. The bytecode of v160.8 was also searched for other loops over an `ObjectSet`, `ObjectMap` or a number-keyed map in the code a map runs. It found one, `Damage.damages`, a table that `Damage.tileDamage` loops over and that keeps its size from one game to the next. Eight runs of containers of explosive cargo under heavy damage gave the same results after a much larger explosion as five did before it. But the table was at its starting size of 64 slots every time, so the probe settles nothing: a run after the table has grown past that is untested. Not examined: logic processors, whose scripts have a wall-clock timeout, the fog of war, `ControlPathfinder`, the AI of rules that no built-in survival map turns on, blocks of the other campaign planet, and mods.

#### A fifth finding: heals that waited for the next game

Every regen projector shares one map, `RegenProjector.mendMap`, from a tile to the health to give the building there. The first projector to update in a tick gives out what is in the map and empties it. The others then write down theirs, which wait for the next tick. So with two or more projectors healing, the map is never empty at the end of a tick, and nothing in the game clears it on a reset. The first projector to update in the next game gave those heals to the buildings on the same tiles.

**What was measured.** Domain in sandbox mode at seed 0, the same game each time: a wall with 50 health, and one regen projector with no power, which can heal nothing.

| The game before it, on the same server | The wall's health without the fix | With the fix |
|---|---|---|
| None, on a fresh server | 50, 5 of 5 | 50, 4 of 4 |
| Two projectors healing a wall on the same tile, stopped part way | 50.35, 7 of 7 | 50, 4 of 4 |

The extra 0.35 is one tick's heal. On Fork, with the blocks put down by a script and no fix, one tick's heal carried over too: 4 of 4 games after two projectors differed from the fresh server's, and 4 of 4 after one projector did not. One projector leaves the map empty.

**The fix.** At every reset, before the map loads, the plugin now also clears `RegenProjector.mendMap`. If the field is missing or has another type, every reset is refused. `test_reset_integration.py` plays the Domain games on a fresh server and requires the wall's health to be the same in both. It failed 3 of 3 times on the plugin before the fix, and once more with only the clearing line taken out. With the fix it passed 4 of 4.

**How far normal play can reach this.** Domain is the only one of the 18 built-in maps where the game lets a team build a regen projector. In the test, the plugin's `place` builds every block, but a script damages the wall and sets the liquid source to hydrogen, which no message can do. A survival game would need silicon, tungsten, oxide, power and hydrogen first. No such game was played.

#### What a run can rely on

- A reset gave the same first observation in every pair, on one server or on two.
- Since the pathfinder fix, every step of every pair of the repeat check's runs repeated exactly, through five waves, with the duos firing, buildings destroyed and, for some seeds, the core lost at the same tick.
- Since a reset also turns off the place sound and empties the entity pools, a full game played before a run no longer changed it: every pair of 12 scripted runs on Maze, to the core's loss, repeated exactly, whatever ran between them.
- In those runs, the only blocks built were two drills that each fed a duo directly, or the scripted agent's copper walls and single conveyor tiles. No conveyor or router carried an item, and a run where they did was found not to repeat.
- Since a building's neighbours have a fixed order, runs with drills, merging belts, routers and duos on Fork repeat too, through wave 2 in the longest: 30 of 30 replays matched, at once, after another game and on a fresh server.
- A longer run of 8 waves, with belts, drills, routers and duos, repeats too: 6 of 6 replays matched, from three fresh servers. The 3 of them on a used server came straight after a full game played to the core's loss.
- Since a reset also clears the waiting physics bodies, a game that is reset just after a unit was added no longer changes the next one, in the cases measured: a block placed with no tick after it, in survival and in sandbox mode, and a game stopped on the tick that spawns a wave.
- Since a reset also clears the waiting heals, a game stopped while two regen projectors healed a wall no longer heals a wall on the same tile in the next one, in the one case measured.
- All of this ran on one machine, on the pinned JDK. It shows that these runs repeat, not that every seeded run does. Runs with large factories, power, liquids, logic processors or units a player builds have not been shown to repeat through waves.
- The measurements cover Fork and Maze in survival mode, with their own waves. A map whose waves need `ControlPathfinder`, or a rule such as `randomWaveAI` with waves off, is outside them. [Seeding](#seeding) lists what a reset cannot reach.

## Messages

- Each message is a 4-byte, big-endian length prefix, then a JSON body in UTF-8.
- Requests and replies pair one to one, in order.
- The map grid is an optional part of the first observation. It sends the tile map as one packed array instead of one JSON object per tile.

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
| Map grid | Optional, first observation only: for each tile, whether a belt fits and which item it yields |

The core, resources, buildings, units and waves are built, in the plugin's `Observation` class. The waves include the enemies in each of the next 10 waves. The buildings are read from the map's tiles, so every building is listed, including a wall, whose block never updates, and an idle conveyor, which the game stops updating while it has nothing to do. The [protocol reference](../../games/mindustry/protocol.md#observe) has the `observe` message, its units of measure, where in Mindustry each value comes from, and how big a reply can get. The map grid is built too, in the `Ground` class. The enemy paths are still a plan.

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

These are the capabilities the core's [adapter interface](architecture.md#capabilities) defines. The Mindustry adapter reports them, in `games/mindustry/adapter/src/bulwark_mindustry/adapter.py`.

| Capability | Value |
|---|---|
| Can pause | Yes |
| Fixed step | Yes, one tick |
| Seeded | Yes for most runs measured: two runs of one seed and one list of actions repeat at every step, on one server or on two. The runs are few, and [What a run can rely on](#what-a-run-can-rely-on) lists them. See [Does a seeded run repeat](#does-a-seeded-run-repeat) |

The bridge is also unthrottled, and sends full state. The interface has no capability for either yet.

## The first proof

The first milestone proves the bridge end to end, before anything else is built on it.

1. One wave's full state comes out of the server as an observation.
2. One turret is placed by a command, and the game builds it.
3. A speed test reports game ticks per second of wall-clock time.

## Measured speed

With the frame wait removed, the headless server ran about 72,000 game ticks per second of wall-clock time, with the wave timer off. That is the median of all 27 timed steps from three runs of the benchmark, on the built-in map Fork. Each run times 9 steps of 10,000 ticks after a 2,000-tick warm-up step, and prints its own 9-step median. The 27-step median is pooled by hand. The three runs had medians of 69,866, 81,197 and 69,624, and the 27 steps ranged from 40,211 to 86,804. The first step of a run is often the slowest. The same machine ran a median of 86,912 with the wave timer off before the pathfinder change, from 66,808 to 89,936, so the new figure is lower. The spread between the three runs (69,624 to 81,197) is too wide to tell how much of the drop the pathfinder change caused. One tick is 1/60 of a second of game time, so this is about 1,200 times real time. It was measured on 2026-11-29 on the code of `main` after the plugin began to run the ground pathfinder on the game thread (the [seeding fix](#does-a-seeded-run-repeat)). The machine was an AMD Ryzen 7 7800X3D 8-core CPU with 16 logical cores, on Windows 11 (10.0.26300). The command, run from the repo, three times:

```
mise exec -- uv run python -m bulwark_mindustry.benchmark
```

The run added no units or buildings, and no enemies were on the map.

Without an option, the benchmark turns the map's wave timer off after its warm-up step, and refuses a step that runs short, rather than report a wrong rate. A step stops at a game over, and on Fork the waves take the core within the 92,000 ticks a benchmark steps, so with the timer on the later steps would run short. So bare steps have no figure with waves on. The figure of about 46,000 ticks per second that an earlier version of this doc gave for it was taken before the pathfinder change and is dropped.

### A whole scripted game

With `--scripted-game`, the benchmark times whole games with waves on. `ScriptedAgent` plays Maze at seed 0, at 600 ticks per decision, until it loses its core at tick 73,160, with 9 waves run. Nine plays, each on a fresh server, took a median of 7.82 s (7.80 to 7.87), which is 9,352 ticks per second (9,301 to 9,379). The time runs from the end of `reset` to the end of the run loop. It holds every step, observation and action, their waits, and the agent's and the adapter's own work. The server's start and the reset, about 0.3 s, are left out. It was measured on 2026-12-24, on the machine above. [Decision 0015](../decisions/0015-time-a-whole-scripted-game-on-maze.md) set the method before the run. The command:

```
mise exec -- uv run python -m bulwark_mindustry.benchmark --scripted-game
```

| Part of the time | Share | Calls in nine plays |
|---|---|---|
| `step` | 65.1% | 1,098 |
| `observe` | 28.9% | 1,098 |
| Actions (`place`, `remove`, `rotate`) | 5.6% | 243 |
| Everything else | 0.5% | |

`step` is the largest part, so it is the first place to look for speed. The shares hold the waits: a paused server serves a request at its next frame, so each call can wait about 1/60 s, and a step about twice that. Counting `step` time alone, the slowest play ran 14,269 ticks per second.

This figure and the 72,000 are not a before and after. The 72,000 is Fork with waves off and nothing built, in 10,000-tick steps on a warmed-up server, on the code of 2026-11-29. This one is Maze with a scripted game, in 600-tick steps on fresh servers, on the code of 2026-12-24. The run does not separate the causes of the gap. It is also one agent on one map. Shorter steps mean more waits, and a slow agent, such as a language model, adds its own time. A recorded game takes a little longer.

## Proof results

The proof has three results. Each rests on a test or a measurement in this repo, and each has a status.

| Result | Status | Where it is shown |
|---|---|---|
| One wave's full state comes out of the server | Done | `test_the_first_wave_brings_the_enemies_the_coming_list_named` in `test_bridge_integration.py` |
| One turret is placed and the game builds it | Done | `test_a_turret_by_the_core_is_built_over_game_time_and_paid_for` in `test_place_integration.py` |
| Speed is measured, and so is seeding | Done. Speed: about 72,000 ticks per second with the wave timer off (median of 27 steps), and about 9,400 over a whole scripted game with waves on, calls and waits counted (median of nine plays). Seeding: the repeat check's runs repeat through five waves, and a run with drills, belts and routers through wave 2 | [Measured speed](#measured-speed), [Does a seeded run repeat](#does-a-seeded-run-repeat), `test_two_runs_of_one_seed_match_at_every_step_through_five_waves` in `test_repeat_integration.py`, and `test_belts_integration.py` |

### One wave's full state

On a fresh Fork, the test observes, then steps to the tick that runs wave 1, then observes again. Before the wave, `observe` lists no units. After it, the units on the field are exactly the enemies the `coming` list named for wave 1: two daggers of the enemy team. The repeat measurement saw one dagger come from each of Fork's two spawn points. Each unit carries its type, position, health and team. The list then moves on by one wave, and the waves after it stay as they were. The same observation also carries the core's health, position and items, and every building.

The [protocol reference](../../games/mindustry/protocol.md#observe) has the `observe` message.

### One turret placed and built

On a fresh Fork, the test places a `duo` by the core. The `place` call runs no ticks and builds nothing by itself. The test then steps one tick at a time and finds that:

- The tile holds a construction site for many ticks, so the build takes game time.
- The core pays copper as the site grows. Some observation shows a site part paid for.
- When the build ends, the tile holds a `duo` of the agent's team with health above 0, and the core has paid exactly the duo's cost, 35 copper.

The plan is carried out by one builder unit, as [Who builds on a server with no player](#who-builds-on-a-server-with-no-player) explains. The [protocol reference](../../games/mindustry/protocol.md#place) has the `place` message.

### Speed and seeding

- **Speed.** About 72,000 game ticks per second of wall-clock time with the wave timer off, the median of 27 timed steps from three benchmark runs (range 40,211 to 86,804). A whole scripted game on Maze, with waves on and its calls and waits counted, ran at a median of 9,352 (range 9,301 to 9,379, nine plays). [Measured speed](#measured-speed) has the machine and the method.
- **Seeding.** `reset` seeds the game's random sources, all but the few that [Seeding](#seeding) lists as out of reach, and every seeded run measured with the plugin's fixes repeats. Before the fix, in all 36 pairs of runs, the observations were the same until wave 1's ground units began to walk, and then they differed, because the ground pathfinder filled its flow fields on wall-clock time. The plugin now builds them on the game thread, once per tick, and every pair repeats. Five more causes turned up later, the last two after a game that left work for a tick that never came. A kind of run not yet measured may hold another. [Does a seeded run repeat](#does-a-seeded-run-repeat) has the measurements, the causes and the fixes.

### What the proof leaves open

- Nothing in seeding. The ground pathfinder builds its flow fields on game time, which was backlog row BW-57.

## Open questions

None. The two that stood here were row BW-57, which put the ground pathfinder on game time, and row BW-58, which turned off the server's own next map after a game over.
