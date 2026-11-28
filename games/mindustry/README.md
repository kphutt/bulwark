---
type: orientation
status: active
created: 2026-11-10
---

# Mindustry pack

The game pack for Mindustry, Anuke's open-source tower-defense and factory game. So far it has a plugin skeleton and a launcher for a headless server.

| Folder | What it contains |
|---|---|
| `plugin/` | The Java plugin that runs on the headless Mindustry server, built with the Gradle wrapper in that folder. So far it logs one line when the server loads it |
| `adapter/` | The Python package `bulwark_mindustry`. It holds the server launcher now, and is the planned home of the adapter that provides the core interface |
| `server/` | Made by the launcher and ignored by git: the downloaded server jar and the server's `config/` folder |
| `maps/` | Planned: maps for repeatable runs |
| `knowledge/` | Planned: game facts an agent can use, such as block costs and enemy types |

## Start a server

With the pinned JDK on your PATH (see the [contributor guide](../../AGENTS.md)), run:

```sh
uv run python -m bulwark_mindustry.server
```

The launcher downloads the headless server jar for the Mindustry version it pins, checks its SHA-256 and refuses to run a jar that does not match. It then builds the plugin, copies it into `server/config/mods/`, and starts the server on a built-in map. The log shows `bulwark plugin loaded` once the server loads the plugin. Type `exit` to stop the server. `--map` and `--mode` pick another built-in map and game mode.

The plan for the plugin and its socket protocol is in [the bridge doc](../../docs/design/mindustry-bridge.md).

This pack is under GPL-3.0-or-later, because its plugin links Mindustry, which is GPL-3.0. Mindustry's source is at <https://github.com/Anuken/Mindustry>. This pack is not affiliated with or endorsed by Anuke.
