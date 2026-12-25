---
type: reference
status: active
created: 2026-11-28
---

# Mindustry bridge protocol

This page is the wire contract between the Java plugin on the Mindustry server and the Python adapter. It covers the framing and the envelope that every message shares. Each message gets its own section under [Messages](#messages), added with the code that handles it. The [bridge doc](../../docs/design/mindustry-bridge.md) explains why the bridge exists and how it is built.

This page describes protocol version 1. The plugin and the adapter are written to this page, so a change here means changing both ends. The plugin's code is in `plugin/`, and the adapter's framing, envelope and client modules are in `adapter/src/bulwark_mindustry/`.

## Connection

- The adapter connects to the plugin over TCP on the loopback address. The plugin accepts no connection on any other address.
- The plugin listens on port 6870, unless the environment variable `BULWARK_BRIDGE_PORT` names another. A value of `0` lets the operating system pick a free port. Once it listens, the plugin logs the line `bulwark bridge listening on 127.0.0.1:<port>` with the port it got.
- One connection carries one client. Both ends send frames on it, and nothing else.
- The adapter sends requests. The plugin sends only replies, one per request, in the order the requests came. The plugin never sends a message nobody asked for.
- The adapter may send a request before the previous reply has come back. The replies still come back in request order.
- The plugin serves requests one at a time, across every connection, in the order they came. A request that runs over several game updates, such as [step](#step), holds every later request, on any connection, until it ends.

## Framing

Every message on the socket is one frame: a 4-byte length prefix, then a body of exactly that many bytes.

| Part | Rule |
|---|---|
| Prefix width | 4 bytes |
| Prefix byte order | Big-endian, also called network byte order: the most significant byte comes first |
| Prefix type | A signed 32-bit integer, two's complement |
| Prefix value | The number of bytes in the body. It does not count the prefix itself |
| Smallest body | 1 byte |
| Largest body | 16 MiB, which is 16,777,216 bytes |
| Body | One JSON value, per RFC 8259, encoded in UTF-8 with no byte order mark |

The frame for the body `{}`, which is 2 bytes, is 6 bytes long. In hex:

```text
00 00 00 02 7b 7d
```

### Why these choices

Both ends read the prefix in a single call, with no parsing.

- Java's `DataOutputStream.writeInt` writes a 4-byte, big-endian, signed integer, and `DataInputStream.readInt` reads one back. `readFully` then reads the body. These are the plain Java streams the plugin already has, so the plugin needs no extra library to frame a message.
- Python's `struct` module reads the same prefix with the format `>i`, and `asyncio.StreamReader.readexactly` reads exactly the prefix, then exactly the body. It raises `IncompleteReadError` if the stream ends part way through.
- The prefix is signed because Java's `int` is signed. The largest body is far below 2^31, so a valid prefix reads as the same positive number on both ends. A prefix with its top bit set reads as negative in Java and fails the size check, which is the behavior we want.

Other length-prefixed protocols made the same choice. The Kafka wire protocol starts every request and response with a 4-byte, big-endian, signed size that does not count itself. Netty's `LengthFieldBasedFrameDecoder`, a common Java framing helper, is often set up with the same shape. PostgreSQL's wire protocol also uses a 4-byte big-endian length, though its length counts itself.

The Language Server Protocol frames its JSON with a text header instead, `Content-Length: <n>` followed by a blank line. That suits a protocol that runs over a process's standard input and output and may grow more headers. Here it would only add work. Each end would have to read and parse a line of text before it knew the body's size, and the bridge has no other headers to send.

The largest body allows for the biggest observation the plan describes: every unit and building on a large map as JSON, with room for a per-tile map grid. A body near the limit takes milliseconds to send over loopback. The limit protects both ends from a bad prefix that would make them allocate gigabytes. If an observation ever needs more, raising the limit is a change to this page and to both ends.

### Bad frames

A receiver checks each prefix before it reads the body.

- A prefix below 1 or above the largest body is a framing error. The receiver cannot trust the rest of the stream, so it stops reading and closes the connection. Before it closes, the plugin sends the replies to every request it had already read, then an error reply with code `-32600` and an `id` of `null`, if it can. It then ends its side of the stream, and reads and drops whatever the adapter still sends, for up to 5 seconds or until the adapter closes. Closing with unread input would make the operating system reset the connection, and a reset can destroy replies the adapter has not read yet.
- A stream that ends part way through a prefix or a body ends the connection. Neither end retries a partial frame.
- A body that is not valid UTF-8, or not valid JSON, is an error in that message only. The frame was read in full, so the stream is still in step. The plugin replies with code `-32700` and an `id` of `null`, and the connection stays open. The plugin also treats as invalid JSON an object that repeats a member name, and objects and arrays nested more than 512 levels deep.

An error reply with an `id` of `null` takes its place in the reply order like any other reply. It goes out only after the replies to every earlier request, so the adapter can tell from the order which request it answers.

### Sending a frame

A sender encodes the whole body first, so it knows its length, then writes the prefix and the body together and flushes. On the plugin, the listener thread is the only thread that writes to the socket, so frames never interleave. In outline:

```java
byte[] body = json.getBytes(StandardCharsets.UTF_8);
out.writeInt(body.length);
out.write(body);
out.flush();
```

```python
body = json.dumps(message, ensure_ascii=False, allow_nan=False).encode("utf-8")
writer.write(struct.pack(">i", len(body)) + body)
await writer.drain()
```

## The envelope

Every body is a JSON-RPC 2.0 request or response object, using a subset of that standard. JSON-RPC 2.0 already defines a request, a reply and an error reply, and the Language Server Protocol also carries it over a byte stream, framed by a text header instead of a binary prefix. Reusing it means the bridge does not invent its own shapes.

The subset:

- Every request has an `id`. JSON-RPC notifications, which have no `id` and get no reply, are not used.
- Batches, which are arrays of requests in one body, are not used. A body is always one object.

### Request

| Field | Type | Rule |
|---|---|---|
| `jsonrpc` | string | Always `"2.0"` |
| `id` | integer | Chosen by the adapter, from 0 to 2,147,483,647, so it fits a Java `int`. The adapter counts up from 0 on each connection and never reuses an `id` on that connection |
| `method` | string | The message name, such as the names under [Messages](#messages) |
| `params` | object | The message's arguments. Leave it out when the message takes none |

```json
{"jsonrpc": "2.0", "id": 7, "method": "example", "params": {"count": 3}}
```

### Reply

| Field | Type | Rule |
|---|---|---|
| `jsonrpc` | string | Always `"2.0"` |
| `id` | integer or null | The `id` of the request this answers. It is `null` only when the plugin could not read the request's `id` |
| `result` | any JSON value | Present when the request succeeded. Each message's section gives its shape |
| `error` | object | Present when the request failed. See [Error reply](#error-reply) |

A reply has exactly one of `result` and `error`, never both.

```json
{"jsonrpc": "2.0", "id": 7, "result": {"done": true}}
```

### Error reply

An error reply means the plugin did not carry out the request. Its `error` object has these fields:

| Field | Type | Rule |
|---|---|---|
| `code` | integer | What kind of error. See the table below |
| `message` | string | One sentence, in plain English, saying what went wrong. This is the reason a person or agent reads |
| `data` | any JSON value | Optional. Details a message's section defines, such as which parameter was wrong |

```json
{"jsonrpc": "2.0", "id": 8, "error": {"code": -32602, "message": "count must be at least 1, got -1."}}
```

The codes from JSON-RPC 2.0 that the bridge uses:

| Code | Name | When |
|---|---|---|
| `-32700` | Parse error | The body is not valid UTF-8 or not valid JSON |
| `-32600` | Invalid request | The body is JSON but not a valid request, or the frame's prefix is out of range |
| `-32601` | Method not found | The plugin has no message with that `method` name |
| `-32602` | Invalid params | `params` is missing a field, has a field of the wrong type, or has a value out of range |
| `-32603` | Internal error | The plugin failed while running a valid request |

JSON-RPC 2.0 leaves the codes from `-32000` to `-32099` for the server to define. Bridge-specific errors take codes from that range, and each one is listed here when a message first needs it.

| Code | Name | When | Added by |
|---|---|---|---|
| `-32000` | No game | The request needs a loaded map, and none is loaded. [observe](#observe), [place](#place), [remove](#remove) and [rotate](#rotate) use it too | [step](#step) |
| `-32001` | Map ended | The map ended, or another one loaded, while the request ran. Also for a [step](#step), [place](#place), [remove](#remove) or [rotate](#rotate) whose `episode` is not the loaded map's | [step](#step) |

An error reply is for a request the plugin could not run. A game action the game itself turns down under its normal rules is a different thing: the request ran, and the game said no. A message whose action the game can turn down says in its section how its `result` reports that.

## Binary parts

This version sends no binary data. Every body is JSON.

The map's [ground](#ground) is a packed array, one byte for each tile. It fits the framing as it stands: the grid goes inside the JSON body as a base64 string. That costs a third more bytes than the raw array and needs no change to either end's frame reader.

This version rules out raw binary frames. The [Framing](#framing) rules say every body is one JSON value, and the [Connection](#connection) rules say the plugin sends one reply per request. Sending the grid as raw frames after a reply would change both rules, so it would be a new version of this page and of both ends.

## Messages

Each message gets a section below, added with the code that handles it. A section gives the `method` name, its `params`, the shape of its `result`, and any bridge-specific error codes it adds.

### hello

Asks the plugin which protocol version it speaks and which Mindustry version it runs on. The adapter sends it first on a new connection, to check that both ends speak the same version before it sends anything else. It reads no game state, so it works before a map is loaded.

`method`: `"hello"`

`params`: none. Leave it out, or send an empty object. Any member in it gets a `-32602` error reply.

`result`:

| Field | Type | Rule |
|---|---|---|
| `protocol_version` | integer | The version of this page the plugin speaks. This page is version `1` |
| `mindustry_version` | string | The Mindustry build the server runs, without the leading `v`, such as `"160.8"` |

```json
{"jsonrpc": "2.0", "id": 0, "method": "hello"}
```

```json
{"jsonrpc": "2.0", "id": 0, "result": {"protocol_version": 1, "mindustry_version": "160.8"}}
```

`hello` adds no bridge-specific error codes.

### reset

Starts a run: loads a map by name, seeds the game's random sources, applies the settings, and replies with the first observation. The game starts paused at tick 0, so the first [step](#step) of `n` ticks ends at tick `n`. Two resets with the same map, seed and settings reply with the same bytes, except for the observation's `episode`, which goes up with each load. See [Repeatable bytes](#repeatable-bytes). A reset works whether or not a map is loaded, and it replaces the map that is.

`method`: `"reset"`

`params`:

| Field | Type | Rule |
|---|---|---|
| `map` | string | The map's name, as [Map names](#map-names) sets it |
| `seed` | integer | The run's seed, from 0 to 9,007,199,254,740,991, which is 2^53 − 1. It must be written as an integer, with no fraction or exponent |
| `settings` | object | Optional. The run's settings, from the table below. Leave it out, or leave a setting out, to take its default |

The settings:

| Setting | Type | Default | Rule |
|---|---|---|---|
| `mode` | string | `"survival"` | The game mode: `"survival"`, `"attack"` or `"sandbox"`. The map's own rules apply on top of the mode, as the server's `host` command applies them. `"attack"` needs a map with a core of the wave team |
| `ground` | boolean | `false` | Whether the first observation carries the map's [ground](#ground): where a belt fits and where a drill would find ore |

The settings are few on purpose. Each one is an input a run record must carry, and each one is checked. Anything else a run needs, the map's own rules set. `pvp` and `editor`, Mindustry's other modes, are left out: a run has one agent on one team, and the editor is not a game.

Any other member in `params` or in `settings` gets a `-32602` error reply, and so does a missing `map` or `seed`, a `seed` out of range or not written as an integer, a `mode` not in the list, and a `ground` that is not `true` or `false`. A map the server does not have gets a `-32602` error reply whose message names the server's built-in maps. The reply's message says which rule the request broke. A refused reset changes nothing: the map that was loaded stays loaded, at the tick it was at.

`result`:

| Field | Type | Rule |
|---|---|---|
| `map` | string | The map's name, as the request gave it |
| `seed` | integer | The seed, as the request gave it |
| `settings` | object | Every setting, with each default filled in, in the order the settings table lists them. `ground` is the one exception: it is there, as `true`, only when it was asked for, so a reset that does not ask for it writes the bytes it always did |
| `observation` | object | The map's first observation, at tick 0, the same object [observe](#observe) replies with |

The `map`, `seed` and `settings` are the run record's fields of the same names in [decision 0004](../../docs/decisions/0004-a-json-run-record-and-a-json-lines-event-log.md), and the reply's `settings` holds the resolved settings that decision asks for. Its seed range is this one.

```json
{"jsonrpc": "2.0", "id": 1, "method": "reset", "params": {"map": "Fork", "seed": 42}}
```

```json
{"jsonrpc": "2.0", "id": 1, "result": {"map": "Fork", "seed": 42, "settings": {"mode": "survival"}, "observation": {"tick": 0, "team": "sharded", "wave": {"number": 1, "countdown_ticks": 14400, "counting": true, "coming": []}, "core": {"block": "core-foundation", "x": 145, "y": 51, "health": 3500.0, "items": {"copper": 200}}, "buildings": [], "units": [], "episode": 1}}}
```

The observation in that reply is cut short for reading: its `coming` list holds 10 waves and its `buildings` list holds the core, as under [observe](#observe).

```json
{"jsonrpc": "2.0", "id": 2, "error": {"code": -32602, "message": "The server has no map named \"Nowhere\". Its built-in maps are Ancient Caldera, Archipelago, Debris Field, Domain, Fork, Fortress, Glacier, Islands, Labyrinth, Maze, Molten Lake, Mud Flats, Passage, Shattered, Tendrils, Triad, Veins, Wasteland."}}
```

#### Map names

- A map's name is its plain name, the name Mindustry shows with its color tags taken out, such as `"Fork"` or `"Mud Flats"`.
- It must match exactly, case and spaces included. The server's `host` command also takes `mud_flats` or `fork` for the same maps. A reset does not, so that one map has one name in a run record.
- The plugin looks among the built-in maps first, the ones inside the server jar, then among the other maps the server has, in its `config/maps` folder. So a built-in name always means the built-in map.

#### What a reset does

The plugin runs these steps on the game thread, in this order, in Mindustry v160.8. The [bridge doc](../../docs/design/mindustry-bridge.md#seeding) lists every random source in the game and says why each one is or is not here.

1. It checks the params and finds the map. In attack mode, it checks that the map has a core of the wave team. A request that fails a check is refused here, before anything changes.
2. It runs `Logic.reset`, which unloads the old map.
3. It sets the game's counters and seeds, as the next table lists, before the map loads, because loading a map can draw random numbers.
4. It loads the map with `World.loadMap`, applies the mode and the map's rules, and starts the game with `Logic.play`, the way the `host` command does. It does not open the game's own network port, which `host` does. The bridge needs none.
5. It seeds the physics worlds that the map's load made, pauses the game, and reads the observation.

| What | Set to |
|---|---|
| `Mathf.rand`, the generator nearly all of the game's random draws come from | Seeded with the seed |
| `GlobalVars.rand`, the generator of the logic processors' `rand` operation | Seeded with the seed plus 2^53 |
| `PhysicsProcess.PhysicsWorld.rand`, one per collision layer, which picks the direction that units stacked on one spot part in | Seeded with the seed plus (2 + the layer) × 2^53 |
| `EntityGroup.lastId`, the next entity id. Ids seed some of the game's own draws through `Mathf.randomSeed` | 0 |
| `Lightning.lastSeed`, the seed of the next lightning bolt | 0 |
| `Time.time`, the game time that timers and air units' drift read | 0 |
| `Groups.freeQueue`, the entities the old map removed that have not gone back to their pools yet, and every pool that `Pools` keeps. A pooled entity, such as a bullet, takes a new id each time it goes back to its pool | Empty, as on a fresh server, so the old map's entities take no ids in the new one |
| `PhysicsProcess.pendingAdds`, the bodies of new units that wait for the next tick to join the physics | Empty, so a unit added just before the reset cannot push the new map's units |
| `RegenProjector.mendMap`, the heals that wait for the next tick, by tile, when two or more regen projectors run | Empty, so the old map's last heals do not go to the new map's buildings |
| `ConstructBlock.lastPlayed`, the wall-clock time of the last place sound. A finished build plays the sound, and draws from `Mathf.rand` for its pitch, depending on how much wall-clock time has passed since then | The largest long, so the sound never plays and a finished build never draws. A headless server plays no sound |
| `GameState.tick` | 0, since `Logic.reset` makes a new `GameState` |

Each generator is an Arc `Rand`, and `Rand.setSeed` hashes the seed it gets, so seeds that differ only in their high bits still start unrelated sequences. A seed above 2^53 − 1 is refused, so the seeds of two generators never meet.

If the map fails to load after the old one is gone, the reply is an error and no map is loaded. A `-32602` error reply says why, if the game gave a reason, and a `-32603` error reply says the map failed to load if it did not. If this Mindustry build lacks one of the fields the table names, or `pendingAdds` or `mendMap` has another type, the plugin refuses every reset with a `-32603` error reply before it changes anything.

#### Neighbours have a fixed order

Each building in Mindustry lists the buildings that touch it, and drills, routers and other blocks take turns through that list. On its own, the game orders the list by the JVM's identity hashes, so two runs of one seed could differ once a drill touched two belt tiles. When the plugin starts, it makes the game list a new building's neighbours by position, west to east and then south to north. A neighbour built later goes at the end. The same actions then give the same order. If this Mindustry build lacks a part of the game the plugin needs for this, the plugin refuses every reset with a `-32603` error reply before it changes anything.

#### The pathfinder runs on game time

Mindustry's ground pathfinder builds the flow fields that wave units walk along. On its own, it does that on a thread of its own, on wall-clock time, so two runs of one seed could differ once the first wave walked. The plugin runs that work on the game thread instead, at the end of every tick:

- When a map loads, the plugin stops the pathfinder's thread and waits for it to end.
- At the end of each tick, it builds every flow field the game has asked for, in full.
- When a tile changes, such as a block built or destroyed, it rebuilds every field, at most once every 6 ticks, the game's own 100 ms at 60 ticks a second.

So a field a unit asks for in one tick is ready for the next tick, on every machine. If this Mindustry build lacks one of the private parts of `Pathfinder` that this needs, the plugin cannot run the pathfinder on game time, and it refuses every reset with a `-32603` error reply before it changes anything. The [bridge doc](../../docs/design/mindustry-bridge.md#the-fix-flow-fields-on-game-time) has the details.

`reset` adds no bridge-specific error codes.

### step

Runs the game for a set number of ticks, then pauses it again, and replies with the game's tick count and whether the game is over.

The plugin keeps the game paused from the moment a map loads. Only a `step` unpauses it, for exactly the ticks it asks for. A tick is always exactly 1/60 of a second of game time, however long it takes on the wall clock. While a step runs, the server does not wait between frames, so the ticks run as fast as the machine allows. The plugin also pauses the game again if anything else unpauses it, such as the server's `pause off` command.

`method`: `"step"`

`params`:

| Field | Type | Rule |
|---|---|---|
| `ticks` | integer | How many ticks to run, from 1 to 1,000,000. It must be written as an integer, with no fraction or exponent |
| `episode` | integer | The `episode` of the observation the step is meant for, from 0 to 2,147,483,647. See [Episode](#episode) |

Both are required. Any other member in `params` gets a `-32602` error reply, and so does a missing, out-of-range or non-integer `ticks` or `episode`. The reply's message says which rule the value broke. A refused step runs no ticks. The plugin checks the params first, then that a map is loaded, then the `episode`.

`result`:

| Field | Type | Rule |
|---|---|---|
| `tick` | integer | The map's game time after the step, in whole ticks, rounded down. A map starts at tick 0, so on a map the plugin has run from the start this is the number of ticks run on it so far |
| `game_over` | boolean | Whether the game on this map is over: the game ended during this step, or before it |
| `winner` | string or null | The name of the team that won, such as `"crux"` when the agent's core fell, or the agent's own team after it won. It is `null` exactly when `game_over` is `false` |

```json
{"jsonrpc": "2.0", "id": 3, "method": "step", "params": {"ticks": 120, "episode": 1}}
```

```json
{"jsonrpc": "2.0", "id": 3, "result": {"tick": 240, "game_over": false, "winner": null}}
```

```json
{"jsonrpc": "2.0", "id": 4, "error": {"code": -32602, "message": "ticks must be at least 1, got 0."}}
```

The reply comes once every tick has run, or once the game ends, as [When the game ends](#when-the-game-ends) sets out. Until then, the plugin serves no later request, on any connection, so a request sent during a step sees the game as the step left it. A step of 1,000,000 ticks can take many seconds, so an adapter that sends a long step needs a read timeout to match. Nothing cancels a step once it starts, and closing the connection does not stop it.

`step` adds two bridge-specific error codes:

- `-32000`, no game: no map is loaded, so there is nothing to step. No ticks run.
- `-32001`, map ended: the `episode` is not the loaded map's, and no tick runs. Or the map ended, or another map loaded, before every tick had run. The message says how many ticks ran. The step stops there. If a map is still loaded, the game is paused. If none is, the next `step` gets `-32000`. A game over is not a map ending: the map stays loaded, and the step reports it in its `result`.

#### When the game ends

A step stops at the end of the tick in which the game ends, so it can run fewer ticks than it asked for. Its reply comes at once, with `game_over` set and the `tick` the game ended at. A step sent once the game is over runs no ticks and replies at once, with the `tick` unchanged. So the last tick of a lost or won game is the `tick` of the first reply that says `game_over`, and no step runs the game past it. A [reset](#reset) or any other map that loads starts a game that is not over.

If the agent's core falls in the 10th tick of a step from tick 100, the reply is:

```json
{"jsonrpc": "2.0", "id": 6, "result": {"tick": 110, "game_over": true, "winner": "crux"}}
```

In Mindustry v160.8, every game over fires a `GameOverEvent`, which names the winner. Two things fire it:

- `Logic.checkGameState` runs at the end of each `Logic.update`. Outside attack mode, it calls a game over won by the wave team, `Rules.waveTeam`, once the agent's team has no core left, and one won by the agent's team once the map's `Rules.winWave` is reached with no enemy left. In attack mode, it calls one once at most one team has a core, or the agent's team has none, won by the first active team that still has a core, or by `derelict` if none has. It runs while the game is paused, too, so a core destroyed between two steps, such as by a console script, ends the game in a frame that runs no tick. The next step then runs no ticks and reports it.
- The server's `gameover` console command fires one, won by the wave team.

The plugin keeps the first game over's winner until `Logic.reset` unloads the map. Every map load runs it first: a [reset](#reset) and the server's `host` command. A game over whose event names no winner counts as won by `"derelict"`, the team Mindustry names when no team is left.

After a game over, the map stays loaded and paused at the tick the game ended in, until the next `reset`, however long the wait. Mindustry's server has its own game over handler, `ServerControl.gameOverListener`, which loads the server's next map `roundExtraTime` seconds of wall-clock time later, 12 by default, or closes the server and unloads the map when it has no next map. The plugin sets that field to null when it starts, and the server's `GameOverEvent` handler skips a null listener. Nothing else in the server loads a map by itself, so the server's `roundExtraTime` setting has no effect while the plugin runs. So the map changes only on a `reset`, from any connection, or on the console's `stop` and `host` commands.

The game over is in the step reply, not in the [observation](#observe), for three reasons. The step is the request that runs the ticks the game ends in, so its reply can say both when the game ended and that it did. An adapter learns of the game over from the reply it already reads, with no extra request. And the observation stays a picture of the game's state, which a run compares byte for byte, while the game over is an event in the run.

### observe

Reads the game's state: the tick, the wave timer and the waves to come, the core and its items, every building and every unit on the map. It runs no ticks and changes nothing, so two `observe` requests with no `step` between them get the same reply, byte for byte.

`method`: `"observe"`

`params`: none. Leave it out, or send an empty object. Any member in it gets a `-32602` error reply.

`result`:

| Field | Type | Rule |
|---|---|---|
| `tick` | integer | The map's game time, in whole ticks, as [step](#step) reports it |
| `team` | string | The team the agent plays: the map rules' default team, such as `"sharded"`. The `core` is this team's |
| `wave` | object | The wave timer and the waves to come. See [Wave](#wave) |
| `core` | object or null | The team's core and its items. See [Core](#core). It is `null` when the team has no core left |
| `buildings` | array | Every building on the map, of every team, the core included. See [Buildings](#buildings) |
| `units` | array | Every unit on the map, of every team. See [Units on the map](#units-on-the-map) |
| `ground` | object | Only in the first observation of a [reset](#reset) with the `ground` setting. It comes just before `episode`. See [Ground](#ground) |
| `episode` | integer | Which map load this is. See [Episode](#episode) |

```json
{"jsonrpc": "2.0", "id": 5, "method": "observe"}
```

```json
{"jsonrpc": "2.0", "id": 5, "result": {"tick": 1, "team": "sharded", "wave": {"number": 1, "countdown_ticks": 14399, "counting": true, "coming": [{"number": 1, "enemies": [{"type": "dagger", "team": "crux", "count": 2}]}, {"number": 2, "enemies": [{"type": "dagger", "team": "crux", "count": 2}]}, {"number": 3, "enemies": [{"type": "dagger", "team": "crux", "count": 4}]}, {"number": 4, "enemies": [{"type": "dagger", "team": "crux", "count": 4}]}, {"number": 5, "enemies": [{"type": "crawler", "team": "crux", "count": 4}, {"type": "dagger", "team": "crux", "count": 6}]}, {"number": 6, "enemies": [{"type": "crawler", "team": "crux", "count": 4}, {"type": "dagger", "team": "crux", "count": 6}]}, {"number": 7, "enemies": [{"type": "crawler", "team": "crux", "count": 6}, {"type": "dagger", "team": "crux", "count": 8}]}, {"number": 8, "enemies": [{"type": "crawler", "team": "crux", "count": 8}, {"type": "dagger", "team": "crux", "count": 8}, {"type": "mace", "team": "crux", "count": 2}]}, {"number": 9, "enemies": [{"type": "crawler", "team": "crux", "count": 8}, {"type": "dagger", "team": "crux", "count": 10}]}, {"number": 10, "enemies": [{"type": "crawler", "team": "crux", "count": 10}, {"type": "dagger", "team": "crux", "count": 10}]}]}, "core": {"block": "core-foundation", "x": 145, "y": 51, "health": 3500.0, "items": {"copper": 200}}, "buildings": [{"block": "core-foundation", "x": 145, "y": 51, "rotation": 0, "health": 3500.0, "team": "sharded"}], "units": [], "episode": 1}}
```

That is the reply on the launcher's map, Fork in survival mode, after one tick. No unit is on the map until the first wave runs. The plugin sends no spaces. The spaces here are only for reading.

After the first wave runs, `units` holds its two daggers, one from each of Fork's two spawn points, such as:

```json
[{"type": "dagger", "x": 220.2809, "y": 268.536, "health": 150.0, "team": "crux"}, {"type": "dagger", "x": 48.628742, "y": 277.1607, "health": 150.0, "team": "crux"}]
```

`observe` adds no error codes of its own. With no map loaded, it gets the `-32000` no game error that [step](#step) added.

#### Units

- **Positions are in tiles.** Tile `(0, 0)` is the bottom-left corner of the map, `x` grows to the right and `y` grows upward. One tile is 8 of Mindustry's world units, and the reply never uses world units. A building's or a core's position is a whole tile, as an integer. A unit moves freely between tiles, so its position is a JSON number with a fraction: a unit at `(3.0, 20.0)` stands on the center of tile `(3, 20)`, and rounding a unit's `x` and `y` to the nearest whole number, with a half rounded up as `World.toTile` does, gives the tile it stands on. Python's `round` rounds a half to the even number, so use `math.floor(x + 0.5)` instead.
- **Times are in ticks**, as whole numbers. A tick is 1/60 s of game time, as under [step](#step).
- **Health is in the game's hit points**, sent as a JSON number with a fraction, such as `3500.0`.
- **Names are the game's internal names**, such as `"core-shard"`, `"copper"` and `"crux"`. They do not change with the game's language.

#### Wave

| Field | Type | Rule |
|---|---|---|
| `number` | integer | The current wave number. A map starts at wave 1, and the number rises by 1 each time a wave runs |
| `countdown_ticks` | integer | The ticks left until the next wave runs, rounded up to a whole tick |
| `counting` | boolean | Whether the countdown is running |
| `coming` | array | The next 10 waves, with the enemies each one spawns. See [Coming waves](#coming-waves) |

While `counting` is `true`, a `step` of exactly `countdown_ticks` ticks ends with the tick that runs the wave: `number` has risen by 1, and the countdown has started again. A step one tick shorter leaves `number` as it was and `countdown_ticks` at 1. `counting` is `false` when the map has waves off or its wave timer off, when the game is over, and while the map's rules hold the countdown until the enemies on the field are dead. While it is `false`, the countdown stands still.

#### Coming waves

`coming` holds exactly 10 waves, in order. The first is the wave the countdown runs to, and its `number` equals the wave's `number`. Each one after it has a `number` 1 higher. Each wave is an object with exactly these two members, in this order:

| Field | Type | Rule |
|---|---|---|
| `number` | integer | The wave's number. When it runs, the wave's `number` rises past it |
| `enemies` | array | The units the wave spawns, as objects with the three members below. It is empty for a wave that spawns none |

Each enemy is an object with exactly these three members, in this order:

| Field | Type | Rule |
|---|---|---|
| `type` | string | The unit type, such as `"dagger"` or `"flare"` |
| `team` | string | The team the units join, almost always the map rules' wave team, such as `"crux"` |
| `count` | integer | How many units of this type the wave spawns on this team, across the whole map. It is always above 0 |

The counts are what the game's own wave code would spawn, from the map's wave rules as they stand now. Each rule, a spawn group, gives a number of units for each place it spawns at: each spawn point on the map, and on an attack map whose waves spawn at cores, each core of the wave team. A group can be limited to one spawn point. The `count` adds up every group's units, at every place it spawns at. So on Fork, which has two spawn points, a group that gives 1 dagger in wave 1 makes a `count` of 2.

The enemies come sorted by `type` and then by `team`, each by its name, so no type and team pair comes twice. Two spawn groups of the same type and team are added together. The order of the groups in the map's rules does not change the reply.

The list holds 10 waves because that is how far ahead the game itself looks, to warn a player that a guardian wave is coming. A wave's enemies cost about 40 to 50 bytes for each type in it, so 10 waves stay a few kilobytes, even on maps with many spawn groups.

The counts are a forecast, not a promise. They can change before a wave runs: if a script or the server changes the map's rules, if a spawn point is added or removed, or on an attack map, if a wave team's core is destroyed or walled in. Each `observe` reads them again. The list is there whether or not `counting` is true: it says what each wave would spawn when it runs, by the countdown or by the server's `runwave` command. The list says nothing about each unit's shield, status effect, items or payload, which the map's rules can also set. The units a wave spawns carrying payloads are counted, but the payload units are not.

#### Core

| Field | Type | Rule |
|---|---|---|
| `block` | string | The core's block, such as `"core-shard"` |
| `x`, `y` | integer | The core's tile. [Buildings](#buildings) says which tile a large block reports |
| `health` | number | The core's health |
| `items` | object | The items in the core. Each member is an item's name, and its value is the amount, a whole number above 0. An item the core has none of is left out |

The items come in the game's own item order, the order of `Vars.content.items()`, which starts `copper`, `lead`, `metaglass`, `graphite`. All the cores of a team share one store of items, so `items` is the team's whole stock.

When the team has more than one core, `core` is the one that comes first in tile order, the order [Buildings](#buildings) gives: the lowest `y`, then the lowest `x`. Every core is also in `buildings`.

#### Buildings

Each building is an object with exactly these six members, in this order:

| Field | Type | Rule |
|---|---|---|
| `block` | string | The building's block, such as `"duo"` or `"conveyor"` |
| `x`, `y` | integer | The building's tile |
| `rotation` | integer | Which way the building faces: `0` right, `1` up, `2` left, `3` down. The game keeps a rotation for every building, but only blocks that turn use it |
| `health` | number | The building's health |
| `team` | string | The building's team, such as `"sharded"`, `"crux"` or `"derelict"` |

A block can cover more than one tile. When its size is odd, `x` and `y` are its center tile. When its size is even, it has no center tile, and they are the tile just below and to the left of its center. So a 3 by 3 core at `(145, 51)` covers the tiles from `(144, 50)` to `(146, 52)`, and a 2 by 2 block at `(10, 10)` covers the tiles from `(10, 10)` to `(11, 11)`. No two buildings share a tile, so no two share an `x` and `y`.

Every building is listed, whether or not its block does anything each tick. A wall is listed, and so is a conveyor that has sat empty for a long time.

The buildings come sorted by tile, row by row: by `y` first, from the bottom, then by `x`, from the left.

#### Units on the map

Each unit is an object with exactly these five members, in this order:

| Field | Type | Rule |
|---|---|---|
| `type` | string | The unit type, such as `"dagger"` or `"flare"` |
| `x`, `y` | number | The unit's position in tiles, with a fraction. See [Units](#units) |
| `health` | number | The unit's health |
| `team` | string | The unit's team, such as `"crux"` or `"sharded"` |

A unit can be just past the edge of the map. On the server, `UnitComp.update` clamps a ground unit to the map's tiles, and an air unit to at most 1 tile outside them. A unit type with `UnitType.bounded` off, such as a missile unit, has no such limit. So a unit's `x` and `y` can be below 0, or past the map's last tile.

The units come sorted by position, row by row like the buildings: by `y` first, then by `x`, each from the lowest. Units at the same position come sorted by `type`, then by `team`, each by its name, then by `health`, from the lowest. Units can share a position, and the air units of one wave spawn on exactly the same spot. Two units that tie on every field are the same text in the reply, so whichever comes first, the bytes are the same. The order never depends on the order the units spawned in, or on the ids the game gives them.

A unit that another unit or a block carries as a payload is not on the map, so it is not listed.

#### Ground

The reply of a `reset` with the `ground` setting holds the map's ground in its observation: for every tile, whether the game would take a belt there, and which item the tile yields to a drill. Without it, a player has no way to find where ore lies or where building is allowed, short of the server's console. An [observe](#observe) never has it, so a player that wants it keeps it from its first observation.

The grid does not give:

- where enemies come from, or the paths they take
- the core's size. The [core](#core) member gives its block and its tile, not how many tiles wide it is
- all the ore inside walls, which a plasma bore mines. Of the built-in maps, only Domain has any. Its beryllium and thorium walls show as tiles that are not open, with their item. Its graphite walls show no item, so `items` does not name graphite
- any change to the ground after the start. It is the map at tick 0, and nothing sends it again

| Field | Type | Rule |
|---|---|---|
| `width`, `height` | integer | The map's size in tiles |
| `items` | array of strings | The items some tile yields, in the game's item order. A map with no ore and no sand lists none |
| `tiles` | string | `width` times `height` bytes as base64 with padding, no line breaks. Tile `(x, y)` is byte `y * width + x`: rows run from the bottom, the way tile coordinates do |

Each byte holds the open flag in bit 0, and the item in bits 1 to 7: `0` for none, or an index into `items` plus one. So `byte & 1` says open, and `byte >> 1` is the item.

- Open is the game's own `Build.validPlace` for a 1 by 1 belt of the player's team, which is the question [place](#place) asks. The belt is a `conveyor`, or a `duct` on a map whose planet does not have conveyors. Of the built-in maps, only Domain is one of those. Open is `false` under the map's walls, on deep water and under the core. It can be `true` under a building the map starts with that the belt may replace: 41 of the conveyors on Archipelago stand on open tiles. The [buildings](#buildings) member names every one. The game also turns down tiles for other reasons, such as the area a map closes off, and open says no for those too. A bigger block needs every tile under it, and can have rules of its own, so an open tile does not promise that it fits.
- The item is `Tile.drop()`: the ore on the tile if it has one, else the item the floor itself yields, such as sand.
- A drill mines one item, picked from the tiles under it by `Drill.countOre`. Tiles whose item is too hard for the drill do not count, and an impact drill also skips thorium. Sand comes last: the drill takes it only when nothing else it can mine is under it, even if most of its tiles yield sand. Among the other items, the one on the most tiles wins, and a tie goes to the later one in the game's item order. Mechanical and pneumatic drills cover 2 by 2 tiles, and the other drills cover more.
- Under a wall the item is whatever the game says, and open is `false`.

Open is read when the map loads, before the player builds anything. Later buildings do not change it, so a player checks its own plans against what it has built.

The grid costs 1.33 bytes a tile in base64. On the 18 built-in maps that is 50,000 bytes on Glacier (150 by 250 tiles) up to 333,336 on Archipelago (500 by 500), against the [largest body](#framing) of 16 MiB. A run logs its first observation once, so its log grows by about the same. On those maps the median reset, of three at each of two seeds, took 0.04 to 0.17 s without the grid and at most 0.03 s more with it. Zlib at level 9 packs the same bytes to between 2.8 KB (Triad) and 12.3 KB (Mud Flats) at those seeds, before base64, and a later version can send that if a player needs it in every observation.

```json
{"width": 3, "height": 2, "items": ["copper", "sand"], "tiles": "AQMAAAUD"}
```

That grid reads, from the bottom row: open, open on copper, shut; then shut, open on sand, open on copper.

#### Where each value comes from

The plugin reads every value on the game thread, from these places in Mindustry v160.8:

| Value | Read from |
|---|---|
| `tick` | `GameState.tick`, rounded down, as `step` reads it |
| `team` | `Rules.defaultTeam`, and its `Team.name` |
| `wave.number` | `GameState.wave`. `Logic.runWave` adds 1 to it |
| `wave.countdown_ticks` | `GameState.wavetime`, rounded up. Each tick, `Logic.update` takes `Time.delta` off it, which the clock keeps at exactly 1, and calls `Logic.runWave` in the tick that brings it to 0. `runWave` then sets it to `Rules.waveSpacing` again. A new map starts it at twice `waveSpacing`, unless the map sets `Rules.initialWaveSpacing` |
| `wave.counting` | The test `Logic.update` makes before it takes time off the countdown: `Rules.waves`, `Rules.waveTimer`, not `GameState.gameOver`, and not `Logic.isWaitingWave()` |
| `core` | The team's `Teams.TeamData.cores` list, through `Team.data()`. The plugin picks the core first in tile order. It does not use `Team.core()`, which returns the list's first entry: the core registered earliest, which depends on the map's history |
| `core.items` | The core's `ItemModule`, through `ItemModule.each`, which skips items with an amount of 0. `CoreBlock.CoreBuild.onProximityUpdate` links every core of a team to one `ItemModule` |
| `buildings` | The map's tiles, `World.tiles`, read row by row. Each tile's `Tile.build` is the building on it, and a building is listed only from its own tile, `Building.tile`, the one `Tile.isCenter()` picks, so a block that covers several tiles is listed once. The plugin does not read `Groups.build`, which holds only the buildings that update now: `Tile.changeBuild` adds a building to it only when its `Block.update` is set, so a wall is never in it, and `BuildingComp.sleep` takes a building out of it once it has had nothing to do for `BuildingComp.timeToSleep`, 60 ticks, such as a conveyor with nothing on it |
| `block` | `Building.block`, and its `Block.name` |
| `x`, `y` | `Building.tileX()` and `Building.tileY()`, the coordinates of `Building.tile`. `Block.sizeOffset` and `Tile.getLinkedTiles` set which tiles a large block covers |
| `rotation` | `Building.rotation` |
| `health` | `Building.health`, a 32-bit float |
| `team` | `Building.team`, and its `Team.name` |
| `units` | `Groups.unit`, the group of every unit on the map, defined in `mindustry.entities.GroupDefs` |
| unit `type` | `Unit.type`, and its `UnitType.name` |
| unit `x`, `y` | `Unit.x` and `Unit.y`, in world units, divided by `Vars.tilesize`, which is 8. Dividing by a power of two loses no precision |
| unit `health` | `Unit.health`, a 32-bit float |
| unit `team` | `Unit.team`, and its `Team.name` |
| `wave.coming` | `Rules.spawns`, the map's list of `SpawnGroup`s, worked out the way `WaveSpawner.spawnEnemies` works out a wave. `Logic.runWave` calls `spawnEnemies` and then adds 1 to `GameState.wave`, so the wave numbered `n` spawns each group's `SpawnGroup.getSpawned(n - 1)` units. `getSpawned` applies the group's `begin`, `end`, `spacing`, `unitAmount`, `unitScaling` and `max`. A group with no `type` spawns nothing. On a campaign sector, the count is scaled by the sector's difficulty, `CampaignRules.difficulty.enemySpawnMultiplier`, rounded as `spawnEnemies` rounds it |
| enemy `count` | That number for each group, times the places the group spawns at, added up by type and team. The plugin counts the places by calling `WaveSpawner`'s own private `eachFlyerSpawn`, for a group whose `UnitType.flying` is true, and `eachGroundSpawn` otherwise, with the group's `SpawnGroup.spawn` filter. `spawnEnemies` spawns the group once at each place they give, so the count follows their rules: the spawn points in `WaveSpawner.getSpawns()`, and, when `Rules.wavesSpawnAtCores` and `Rules.attackMode` are set, the wave team's cores. For ground units, it also follows `GameState.hasSpawns()` and skips a core with no clear ground around it |
| enemy `team` | `SpawnGroup.team`, or `Rules.waveTeam` when the group sets none, as `WaveSpawner.spawnUnit` picks it |

#### Episode

The plugin counts map loads from the start of the server: 1 for the first map, and one more for each load after it, whoever asked for it. A [reset](#reset) loads a map, and so does the server's console. The count is the `episode`, and the loaded map's observation reports it, so two observations of one map carry the same `episode`.

A sender that holds an observation can tell from `episode` whether its map is still the one loaded. The [step](#step), [place](#place), [remove](#remove) and [rotate](#rotate) messages take the `episode` as a required param, and refuse a request for any other. The check and the action, or the step's first tick, run together on the game thread, so no map load comes between them. This is what stops an action or a step meant for one map from landing on the next, such as after a `reset` on another connection to the same bridge or a map loaded from the server's console. A refused step runs no tick, even when the new map is already past the tick the sender expects. Nothing else of the request needs the sender to observe first.

The `episode` is not part of the game. It counts loads on this server, so a second run on one server gets a higher `episode` than the first. A run record or a comparison of two runs must leave it out of the bytes it compares, as [Repeatable bytes](#repeatable-bytes) says.

#### Repeatable bytes

The same game state always gives the same reply body, except for the `episode`, which counts map loads on the server and so differs between runs. A seeded run can be checked against another by a hash of each observation without its `episode`. Three rules make that hold:

- Every object's members come in the order this section lists them.
- The items come in the game's item order, the buildings in tile order, the `core` of a team with several is the first in tile order, the units by position and then by every other field, and each wave's enemies by type and team. None of them depends on the order the game happens to store things in, the order units spawned in, or the order the map's rules list its spawn groups in.
- Java's `Float.toString` writes each health value and each unit position, and it gives the same text for the same value every time on a given JDK. The plugin never writes a value that is not a finite number.

A float's text can differ between JDK versions, so compare hashes only between runs on the same JDK. The repo pins the JDK in `mise.toml`.

#### Size

Each building costs about 80 to 95 bytes of the reply, depending on the lengths of its names and numbers. Each unit costs about 70 to 100 bytes, mostly for its position: one test put 10,842 daggers on Fork, and the reply was 774,769 bytes, about 71 bytes for each unit. A unit with a long type name and a position written to eight digits each way costs closer to 100. The coming waves cost a few kilobytes, and the rest of the reply is a few hundred bytes. So a reply holds about 170,000 buildings and units together before it reaches the [largest body](#framing) of 16 MiB. That reply took about 50 ms from the request to its last byte.

Of the 18 built-in maps, 13 start with 5 buildings or fewer, and the most, Archipelago, starts with 90. A map at the editor's largest size, 800 by 800 tiles, covered wall to wall with one-tile blocks, would hold 640,000 buildings and would not fit. To find the buildings, the plugin looks at each of the map's tiles once. That took about 0.6 ms on Archipelago, 500 by 500 tiles, and the time grows with the map's area, so it would be about 1.5 ms at 800 by 800. If a reply ever goes over the largest body, the plugin sends a `-32603` internal error reply in its place, which says the reply was too large, and the connection stays open.

Each building and each unit names its members in full, rather than packing them into an array, so that a person or an agent can read a reply as it stands, and so that a later version can add a member without breaking readers of this one. If real maps ever come close to the limit, a new version of this page can pack the buildings and units into a smaller form.

### place

Asks the game to build a block on a tile, under its normal rules. The build is real: the team's builder flies to the tile, the block goes up over game time, and the core pays the block's cost as the build goes. `place` itself runs no ticks. It only checks the plan and queues it, and the build happens during later [step](#step)s.

`method`: `"place"`

`params`:

| Field | Type | Rule |
|---|---|---|
| `block` | string | The block's internal name, such as `"duo"` or `"conveyor"`, as [observe](#units) names blocks |
| `x`, `y` | integer | The block's tile, from 0 to 32,767. For a block bigger than one tile, this is the tile [observe](#buildings) reports for it: the center, or for an even size the tile just below and to the left of the center |
| `rotation` | integer | Which way the block faces, from 0 to 3: `0` right, `1` up, `2` left, `3` down. Every block keeps it, and only blocks that turn, such as a conveyor, use it |
| `episode` | integer | The `episode` of the observation the plan was made from, from 0 to 2,147,483,647. See [Episode](#episode) |

All five are required, and each integer must be written with no fraction or exponent. A missing, unknown, wrongly typed or out-of-range param gets a `-32602` error reply, and so does a `block` that names no block in the game. The reply's message says which rule the value broke. With no map loaded, `place` gets the `-32000` no game error. With a map loaded whose `episode` is not the param's, it gets the `-32001` map ended error, and the plan is not queued. The plugin checks the params first, then that a map is loaded, then the `episode`.

`result`: an accepted plan has the one member `accepted`, set to `true`. A plan the game would not build has `accepted` set to `false`, then a `reason`, in that order. A refused plan changes nothing.

| Field | Type | Rule |
|---|---|---|
| `accepted` | boolean | Whether the plan was queued |
| `reason` | string | Only when `accepted` is `false`: one sentence saying why |

```json
{"jsonrpc": "2.0", "id": 6, "method": "place", "params": {"block": "duo", "x": 149, "y": 51, "rotation": 0, "episode": 1}}
```

```json
{"jsonrpc": "2.0", "id": 6, "result": {"accepted": true}}
```

```json
{"jsonrpc": "2.0", "id": 7, "result": {"accepted": false, "reason": "lancer costs 70 lead, but the core has 0."}}
```

A plan is refused, and its reason says so, when:

| Reason | Example |
|---|---|
| The team has no core | `The team has no core, so no unit can build.` |
| The core's unit cannot build. No core in the base game has such a unit, so this is for a modded core | `The core's unit, <unit>, cannot build.` |
| The block is not one the team can build on this map, such as a hidden or banned block | `build1 is not a block the team can build on this map.` |
| The block would reach past the edge of the map | `duo at (32767, 0) would reach past the edge of the map.` |
| A tile the block would cover holds a building or a wall it cannot replace | `duo at (145, 51) would overlap core-foundation at (145, 51).` |
| A unit stands where a solid block would go | `A unit is in the way of duo at (149, 51).` |
| Any other placement rule of the game, such as deep water or an enemy core nearby | `The game's placement rules do not allow duo at (10, 12).` |
| The core does not hold the block's whole cost now | `lancer costs 70 lead, but the core has 0.` |
| The tile holds a part-built site of the same block, and the core does not hold what is left to pay | `duo still needs 21 copper to finish, but the core has 0.` |
| The team is at its unit cap, so the plugin cannot make a builder | `The team is at its unit cap, so there is no unit to build with.` |

The checks run in that order, and the reason names the first one that fails. A cost check names the first item short, in the order of the block's cost.

#### How the build runs

In Mindustry only a unit builds, and a server with no player has no unit for the agent's team. So the plugin keeps one builder: a unit of the core's own unit type, such as `beta` for `core-foundation`, the unit a player would get from that core. The plugin makes it at the core with the first accepted `place`, and again with the next one after it dies. It is an ordinary unit of the team, and `observe` lists it under `units`. The game's own builder AI flies it to its first plan, and the game builds the plan while the unit is in range. It builds only what `place` queued, and it shoots at enemies in range while it has nothing to build.

- The builder works on one plan at a time, in the order they were placed. It moves past a plan it cannot work on yet, such as one out of range or one the core cannot pay for, and comes back to it.
- While a block goes up, its tile holds the game's construction block, named `build` and then the block's size, such as `"build1"` for a duo. `observe` lists it under `buildings`, and the block appears there with its own name once it is done.
- The core pays as the build goes, a share of each item at a time, so a site part way up has cost part of the block's price. When the block is done, the core has paid its whole cost, `block`'s cost times the map's build cost multiplier.
- The plugin checks the cost only when the plan is placed. If another build uses the items in the meantime, the site waits until the core has them again.
- A second `place` on a tile that already has a queued plan replaces that plan.
- If the builder dies, the plans it held are lost. A site already started stays, and placing the same block on it again carries the build on from where it stopped. That place needs only what the site still has to pay, not the whole cost.

#### Where each check comes from

The plugin makes the checks that Mindustry v160.8's `BuilderComp.updateBuildLogic` makes before it starts a plan, and one of its own:

| Check | Read from |
|---|---|
| The block is buildable | `Block.unlockedNowHost()`, `Block.environmentBuildable()` and `Block.isPlaceable()`, the test `BuilderComp` makes before it builds a plan of any team but the wave team |
| The tile is free | `Build.validPlace`, the game's placement rules. When it fails, the plugin looks at the tiles the block would cover to name the cause, and `Build.validPlaceIgnoreUnits` tells a unit in the way from the rest |
| The cost | The block's `requirements`, each times `Rules.buildCostMultiplier`, rounded, against the core's `ItemModule`. On a part-built site of the same block, `ConstructBuild.progress` times that cost, rounded down, counts as paid. This one is the plugin's: the game would start a plan with one of each item and wait for the rest, and the plugin refuses it up front instead, so an agent learns at once that it cannot pay. Maps with infinite resources skip it |
| The builder | The core block's `CoreBlock.unitType`, made with `UnitType.create` and controlled by `BuilderAI` with `onlyAssist` set, so it never rebuilds the team's broken blocks on its own. `UnitComp.add` kills a unit that takes its team over the unit cap |

`place` adds no bridge-specific error codes. With no map loaded, it gets the `-32000` no game error that [step](#step) added, and with the wrong `episode`, the `-32001` map ended error.

### remove

Asks the game to deconstruct the building on a tile, under its normal rules. The deconstruction is real: the team's builder, the one [place](#place) makes, flies to the tile and takes the building down over game time, and the core is refunded as it goes. `remove` itself runs no ticks. It only checks the request and queues it, and the work happens during later [step](#step)s. It never removes a building at once.

`method`: `"remove"`

`params`:

| Field | Type | Rule |
|---|---|---|
| `x`, `y` | integer | A tile the building covers, from 0 to 32,767. For a block bigger than one tile, any tile it covers works, not only the one [observe](#buildings) reports |
| `episode` | integer | As for [place](#place) |

All three are required, and each integer must be written with no fraction or exponent. A missing, unknown, wrongly typed or out-of-range param gets a `-32602` error reply, and the reply's message says which rule the value broke. With no map loaded, `remove` gets the `-32000` no game error. With a map loaded whose `episode` is not the param's, it gets the `-32001` map ended error, and nothing is queued.

`result`: the same two shapes as [place](#place). A queued removal has the one member `accepted`, set to `true`. A request the game would not carry out has `accepted` set to `false`, then a `reason`, in that order, and changes nothing.

```json
{"jsonrpc": "2.0", "id": 8, "method": "remove", "params": {"x": 149, "y": 51, "episode": 1}}
```

```json
{"jsonrpc": "2.0", "id": 8, "result": {"accepted": true}}
```

```json
{"jsonrpc": "2.0", "id": 9, "result": {"accepted": false, "reason": "There is no building at (149, 51) to remove."}}
```

A request is refused, and its reason says so, when:

| Reason | Example |
|---|---|
| The team has no core | `The team has no core, so no unit can build.` |
| The core's unit cannot build. No core in the base game has such a unit, so this is for a modded core | `The core's unit, <unit>, cannot build.` |
| The tile is past the edge of the map | `(32767, 32767) is past the edge of the map.` |
| The tile holds no building: it is empty, or only ore, a floor or a static wall | `There is no building at (149, 51) to remove.` |
| The building belongs to a team the agent's team cannot act on | `duo at (149, 51) belongs to crux, so sharded cannot remove it.` |
| The building is the team's core. The game lets a team remove a core only when the map's rules let it build and configure cores and the team has another one | `core-foundation at (145, 51) is the team's core, and the game does not let a team remove it.` |
| Any other rule of the game | `The game's rules do not allow removing duo at (149, 51).` |
| The team is at its unit cap, so the plugin cannot make a builder | `The team is at its unit cap, so there is no unit to build with.` |

The checks run in that order, and the reason names the first one that fails. A building of the derelict team can be removed, as it can in the game.

#### How the removal runs

- The builder works through plans in the order they were queued, as it does for `place`. A second `remove`, or a `place`, on a tile that already has a queued plan replaces that plan.
- When the builder reaches the building, the game swaps it for its construction site, the block named `build` and then the size, such as `"build1"`. [observe](#buildings) lists it under `buildings` while the site comes down, and nothing stands there once it is gone.
- The site's progress falls at the builder's build speed, so a removal takes about as long as the build did. The core is paid as the progress falls: the block's cost, times the map's build cost multiplier and `Rules.deconstructRefundMultiplier`, which is 0.5 by default. Items the core has no room for are lost, as in the game.
- A block with `instantDeconstruct` set goes the moment the builder reaches it.
- If the builder dies, the plan it held is lost. A site that has started coming down stays, and another `remove` on its tile carries on from where it stopped.

#### Where each check comes from

| Check | Read from |
|---|---|
| The building can be removed | `Build.validBreak`, the test `BuilderComp.updateBuildLogic` makes before it starts a breaking plan: the block is not air, and `Block.canBreak`, `Tile.breakable` and `Tile.interactable` allow it. The plugin first refuses a tile with no `Tile.build`, so it never removes a static wall or ore. When `validBreak` fails, the plugin reads `Tile.interactable` and `CoreBlock` to name the cause |
| The plan | `new BuildPlan(x, y)`, the breaking plan a player's removal queues. `BuilderComp` calls `Build.beginBreak` for it, then `ConstructBlock.ConstructBuild.deconstruct` each update, which pays the core |
| The builder | The same unit as for `place`: the core block's `CoreBlock.unitType`, controlled by `BuilderAI` with `onlyAssist` set |

`remove` adds no bridge-specific error codes. With no map loaded, it gets the `-32000` no game error that [step](#step) added, and with the wrong `episode`, the `-32001` map ended error.

### rotate

Turns a placed block to face a direction, the way a player's rotate key does. It takes effect at once: `rotate` runs no ticks, uses no builder and costs nothing, and the next [observe](#buildings) reports the new `rotation`.

`method`: `"rotate"`

`params`:

| Field | Type | Rule |
|---|---|---|
| `x`, `y` | integer | A tile the building covers, from 0 to 32,767 |
| `rotation` | integer | Which way the block should face, from 0 to 3, as for [place](#place): `0` right, `1` up, `2` left, `3` down |
| `episode` | integer | As for [place](#place) |

All four are required, and each integer must be written with no fraction or exponent. A missing, unknown, wrongly typed or out-of-range param gets a `-32602` error reply, and so does a `rotation` outside 0 to 3. With no map loaded, `rotate` gets the `-32000` no game error. With a map loaded whose `episode` is not the param's, it gets the `-32001` map ended error, and nothing is turned.

`result`: the same two shapes as [place](#place). A rotated block has the one member `accepted`, set to `true`. So does a block that already faces `rotation`, which stays as it is. A request the game would not carry out has `accepted` set to `false`, then a `reason`, in that order, and changes nothing.

```json
{"jsonrpc": "2.0", "id": 10, "method": "rotate", "params": {"x": 149, "y": 51, "rotation": 2, "episode": 1}}
```

```json
{"jsonrpc": "2.0", "id": 10, "result": {"accepted": true}}
```

```json
{"jsonrpc": "2.0", "id": 11, "result": {"accepted": false, "reason": "duo at (149, 51) cannot be rotated."}}
```

A request is refused, and its reason says so, when:

| Reason | Example |
|---|---|
| The tile is past the edge of the map | `(32767, 0) is past the edge of the map.` |
| The tile holds no building | `There is no building at (149, 51) to rotate.` |
| The building belongs to a team the agent's team cannot act on | `duo at (149, 51) belongs to crux, so sharded cannot rotate it.` |
| The block cannot be rotated: a turret, a wall, the core, a construction site and most other blocks | `duo at (149, 51) cannot be rotated.` |

The checks run in that order, and the reason names the first one that fails. Rotating needs no builder, so it works with no core.

#### How the rotation runs

The game turns a block one quarter at a time, so the plugin calls it once for a quarter turn, twice for a half turn, and once the other way for three quarters, and the block ends facing `rotation`.

#### Where each check comes from

| Check | Read from |
|---|---|
| The building may be rotated | The test `DesktopInput` makes before the player's rotate key calls `Call.rotateBlock`: the building is on the player's team, and its block has both `Block.rotate` and `Block.quickRotate` set. The plugin names the cause from `Building.interactable` and those two flags |
| The turn | `Call.rotateBlock` with no player, which runs `InputHandler.rotateBlock`: it sets `Building.rotation` one quarter on, then calls `updateProximity` and `noSleep` |

`rotate` adds no bridge-specific error codes. With no map loaded, it gets the `-32000` no game error that [step](#step) added, and with the wrong `episode`, the `-32001` map ended error.
