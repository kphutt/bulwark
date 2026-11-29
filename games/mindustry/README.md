---
type: orientation
status: active
created: 2026-11-10
---

# Mindustry pack

The game pack for Mindustry, Anuke's open-source tower-defense and factory game. So far it has a launcher for a headless server, and a plugin that answers the `hello`, `reset`, `step`, `observe`, `place`, `remove` and `rotate` messages over a local socket. The plugin keeps the game paused once a map loads, `reset` starts a seeded run on a named map, `step` runs a set number of ticks, `observe` reads the core, its items, every building and the wave timer, `place` asks the game to build a block under its normal rules, `remove` asks it to deconstruct one, and `rotate` turns a placed block.

| Folder | What it contains |
|---|---|
| `plugin/` | The Java plugin that runs on the headless Mindustry server, built with the Gradle wrapper in that folder. It listens on the loopback address and answers the messages in the [protocol reference](protocol.md) |
| `adapter/` | The Python package `bulwark_mindustry`: the server launcher, a client that frames messages as the protocol sets, and `MindustryAdapter`, which provides the core's adapter interface over that client. Its module docstring gives the schema of its observations and actions |
| `server/` | Made by the launcher and ignored by git: the downloaded server jar and the server's `config/` folder |
| `maps/` | Planned: maps for repeatable runs |
| `knowledge/` | Planned: game facts an agent can use, such as block costs and enemy types |

## Start a server

With the pinned JDK on your PATH (see the [contributor guide](../../AGENTS.md)), run:

```sh
uv run python -m bulwark_mindustry.server
```

The launcher downloads the headless server jar for the Mindustry version it pins, checks its SHA-256 and refuses to run a jar that does not match. It then builds the plugin, copies it into `server/config/mods/`, and starts the server on a built-in map. The log shows `bulwark plugin loaded` once the server loads the plugin, then `bulwark bridge listening on 127.0.0.1:6870` once its socket is open. Type `exit` to stop the server. `--map` and `--mode` pick another built-in map and game mode.

## Run the integration tests

The integration tests start a real server through the launcher, on ports the OS picks, and talk to the plugin over its socket. The plugin's socket and Mindustry's game port each get their own free port, so two runs on one machine do not collide. They carry the pytest mark `integration`, so a plain pytest run and the git hooks leave them out. Run them from the repo folder with the pinned JDK:

```sh
mise exec -- uv run python -m pytest -m integration
```

The first run downloads the server jar, so it needs the network. Later runs take about 25 seconds.

The plan for the plugin is in [the bridge doc](../../docs/design/mindustry-bridge.md), and its wire contract is in [the protocol reference](protocol.md).

This pack is under GPL-3.0-or-later, because its plugin links Mindustry, which is GPL-3.0. Mindustry's source is at <https://github.com/Anuken/Mindustry>. This pack is not affiliated with or endorsed by Anuke.
