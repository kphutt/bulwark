---
type: explanation
status: active
created: 2026-11-10
---

# Mindustry bridge: the plan

This is the planned bridge for the Mindustry game pack. So far the socket, its threads and the `hello` message are built, as the [protocol reference](../../games/mindustry/protocol.md) describes. The rest is a plan. Where this doc says "the bridge does" about a part that is not built, read "the bridge is planned to do".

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
4. The headless server's wait between frames is removed, so ticks run as fast as the machine allows.

The fixed timestep makes a tick the same length of game time on every machine. Removing the frame wait lets ticks run back to back. The bridge proof measures how many ticks run per second of wall-clock time.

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

## How construction works

Construction is real, not instant. An agent's "place a turret" command asks the game to build it under its normal rules. The build costs resources and takes game time, and the observation reports its progress. A plan the game refuses, such as one the core cannot afford, comes back as a refused action with a reason.

A strategy tested with instant building could fail in the real game, where building takes time and resources. Real construction rules that out.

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

## Open questions

- Which unit builds a structure on a headless server with no player, or whether the plugin starts construction directly.
- Whether the same seed and the same actions give the same run.
- How fast the server runs with the frame wait removed, on an ordinary machine.
