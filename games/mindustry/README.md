---
type: orientation
status: active
created: 2026-11-10
---

# Mindustry pack

The game pack for Mindustry, Anuke's open-source tower-defense and factory game. It has a launcher for a headless server, a Python adapter, two scripted agents, and a plugin that answers the `hello`, `reset`, `step`, `observe`, `place`, `remove` and `rotate` messages over a local socket. The plugin keeps the game paused once a map loads, `reset` starts a seeded run on a named map, `step` runs a set number of ticks, `observe` reads the core, its items, every building, every unit, the wave timer and the coming waves, `place` asks the game to build a block under its normal rules, `remove` asks it to deconstruct one, and `rotate` turns a placed block.

| Folder | What it contains |
|---|---|
| `plugin/` | The Java plugin that runs on the headless Mindustry server, built with the Gradle wrapper in that folder. It listens on the loopback address and answers the messages in the [protocol reference](protocol.md) |
| `adapter/` | The Python package `bulwark_mindustry`: the server launcher, a client that frames messages as the protocol sets, `MindustryAdapter`, which provides the core's adapter interface over that client, and the scripted agents in `bulwark_mindustry.agents`. The adapter's module docstring gives the schema of its observations and actions |
| `server/` | Made by the launcher and ignored by git: the downloaded server jar and the server's `config/` folder |
| `maps/` | Not used. No map file is committed here, because Mindustry's map files have no license of their own. Test runs load the built-in maps by name, listed under [Test maps](#test-maps) |
| `knowledge/` | Planned: game facts an agent can use, such as block costs and enemy types |

## Start a server

With the pinned JDK on your PATH (see the [contributor guide](../../AGENTS.md)), run:

```sh
uv run python -m bulwark_mindustry.server
```

The launcher downloads the headless server jar for the Mindustry version it pins, checks its SHA-256 and refuses to run a jar that does not match. It then builds the plugin, copies it into `server/config/mods/`, and starts the server on a built-in map. The log shows `bulwark plugin loaded` once the server loads the plugin, then `bulwark bridge listening on 127.0.0.1:6870` once its socket is open. Type `exit` to stop the server. `--map` and `--mode` pick another built-in map and game mode.

## Test maps

Test runs load these built-in maps by name from the server jar, so no map file is committed. The list is `TEST_MAPS` in `bulwark_mindustry.maps`, and a test checks that this table and the constant agree.

| Map | Game mode | Why it is here |
|---|---|---|
| Fork | survival | The launcher's default. Two ground spawn points, 2 daggers in wave 1, a foundation core and 200 copper |
| Maze | survival | A light ground start: 1 dagger in wave 1, a shard core and 200 copper. Tendrils ties it |
| Debris Field | survival | The one air start: 1 flare in wave 1, a shard core and 100 copper |

All three use survival, the mode the test runs play. Attack mode is not an option: it needs a core of the wave team, and the plugin refused it on all 18 built-in maps. A reset on any of them at one seed gives the same first observation each time.

## The scripted agent

`ScriptedAgent` in `bulwark_mindustry.agents` is the baseline that later agents are measured against. `IdleAgent`, next to it, sends no actions.

Maze has copper ore, and the run's seed decides where it lies. At seed 0, the nearest that a drill can stand on is about 15 tiles east of the core. The agent does not mine it. An observation says where the ore is only when the [reset asks for it](protocol.md#ground). The runs of this agent do not ask, so it builds no drills and no turrets, and the 200 copper the core starts with is all it ever has. It works with two things that cost almost nothing:

- **The builder.** The plugin makes one builder unit with the first accepted `place`, and a new one after it dies. Its gun reaches farther than a dagger's.
- **A wall shield.** In the runs measured, a dagger with a building of the agent's team in range stopped there and shot it. Three large copper walls east of the core stop the daggers there, out of range of the core and of the builder parked behind the shield, and the builder shoots them.

The game's builder AI keeps the builder about 25 tiles from whatever it is building, moves it only straight toward or away from that block, and leaves it where its last build ended. So when the builder strays from its post, the agent places a 1-copper conveyor on the line from the builder through the post, 21.4 tiles beyond the post, or removes the conveyor already there, and that pulls the builder back. The module docstring gives the rules in order.

On Maze, with `steps_per_decision` 600 and `max_steps` 60,000, measured through the core loop with `MindustryScorer`:

| Agent | Seeds | `waves_run` | Outcome | `core_health` at the end |
|---|---|---|---|---|
| `IdleAgent` | 0, 1 and 2 | 2 | loss, at tick 23,168 on seed 0 | 0 |

Played to the end, the scripted agent's core falls on seed 0 at tick 73,160, with 9 waves run. That is one map and one seed. `test_agents_integration.py` records both agents at seed 0 with the 60,000 cap, so it stops the scripted run before the core falls, and checks that the scripted one ranks higher.

## Run the integration tests

The integration tests start a real server through the launcher, on ports the OS picks, and talk to the plugin over its socket. The plugin's socket and Mindustry's game port each get their own free port, so two runs on one machine do not collide. They carry the pytest mark `integration`, so a plain pytest run and the git hooks leave them out. Run them from the repo folder with the pinned JDK:

```sh
mise exec -- uv run python -m pytest -m integration
```

The first run downloads the server jar and Gradle, so it needs the network. A full run on a Windows PC took 272 seconds.

GitHub runs them on every pull request into `main`, except one that changes only docs, and on pushes to `main`. To run them there without a pull request, push your branch, then start the workflow on it:

```sh
gh workflow run integration.yml --ref <branch>
```

The design of the plugin is in [the bridge doc](../../docs/design/mindustry-bridge.md), and its wire contract is in [the protocol reference](protocol.md).

## Licenses of Mindustry's assets

[Decision 0001](../../docs/decisions/0001-license-by-folder-mit-core-and-per-game-packs.md) checked Mindustry's code license only. This section records what Mindustry's own repository says about its art, sound, maps and other assets. Every link is to the `v160.8` tag, the version this pack pins. This is a reading of those files, not legal advice.

| Asset | Where it lives at `v160.8` | License stated there |
|---|---|---|
| Built-in maps | [`core/assets/maps/`](https://github.com/Anuken/Mindustry/tree/v160.8/core/assets/maps), as `.msav` files in `default`, `erekir` and `serpulo` folders | None of its own. Only the repository's license applies |
| Art | [`core/assets-raw/sprites/`](https://github.com/Anuken/Mindustry/tree/v160.8/core/assets-raw/sprites) and [`core/assets/sprites/`](https://github.com/Anuken/Mindustry/tree/v160.8/core/assets/sprites) | None of its own. Only the repository's license applies |
| Sound and music | [`core/assets/sounds/`](https://github.com/Anuken/Mindustry/tree/v160.8/core/assets/sounds) and [`core/assets/music/`](https://github.com/Anuken/Mindustry/tree/v160.8/core/assets/music) | None of its own. Only the repository's license applies |
| Fonts | [`core/assets/fonts/`](https://github.com/Anuken/Mindustry/tree/v160.8/core/assets/fonts) | None of its own. The folder holds font files and no license or credit file |

What the sources say:

- The repository has one license file, [`LICENSE`](https://github.com/Anuken/Mindustry/blob/v160.8/LICENSE), and it is the plain GPL-3.0 text. It has no exception for assets. GitHub also detects it as GPL-3.0 ([license API](https://api.github.com/repos/Anuken/Mindustry/license)).
- The asset folders hold no separate license, credit or notice file. The map, sound and music folders hold only data files, and the maps hold only `.msav` files.
- The [README](https://github.com/Anuken/Mindustry/blob/v160.8/README.md#ai) says the game's art, music, sounds and icons are not AI-generated. It says nothing about their license.
- [`CONTRIBUTING.md`](https://github.com/Anuken/Mindustry/blob/v160.8/CONTRIBUTING.md) says nothing about the license of contributed assets. It asks contributors to add their name to the [contributors list](https://github.com/Anuken/Mindustry/blob/v160.8/core/assets/contributors) for the game's credits.
- Section 14 of the [`LICENSE`](https://github.com/Anuken/Mindustry/blob/v160.8/LICENSE) says: "If the Program does not specify a version number of the GNU General Public License, you may choose any version ever published by the Free Software Foundation." Mindustry names no version number, so GPL-3.0-or-later in this pack's `REUSE.toml` claims nothing beyond that grant.

What the sources do not say:

- No file states that the art, sound, music or maps are under the GPL, or under any other license. The GPL-3.0 reading is the natural one, since the assets sit in the same repository under the same license file. It is a reading, not a statement.
- No file says who made each map, sound, track or font. Some may come from contributors or third parties, and nothing in the repository records their terms.

### May a map file be committed here?

Not a copy of a Mindustry map. The sources do not clearly license maps, and no file records who made each one. Committing one means guessing at its terms. Do not do that. The same goes for any copied art, sound, music or font.

Two safe paths:

1. Use the built-in maps by name. `--map` on the launcher already does this, and nothing is copied into this repo.
2. For a map that must be committed, make it with this project: build it in Mindustry's map editor from scratch, or write it with a script from this repo. Then it is our own work, and `REUSE.toml` can mark its folder with the license the project picks. Do not start from a Mindustry map and edit it.

If a committed copy of a Mindustry map is ever needed, ask Mindustry's author in writing for the map's license first, and record the answer here with a link.

## License

This pack is under GPL-3.0-or-later, because its plugin links Mindustry, which is GPL-3.0. Mindustry's source is at <https://github.com/Anuken/Mindustry>. This pack is not affiliated with or endorsed by Anuke.
