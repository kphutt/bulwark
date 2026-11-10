---
type: orientation
status: active
created: 2026-11-10
---

# bulwark

A framework for AI agents that play games, starting with Mindustry.

bulwark is at the design stage. The docs below describe the plan. There is no code yet.

## What it is

bulwark has two parts: a core shared by every game, and one pack per game.

- The core works for any game. It asks the agent for actions, sends them to the game, records what happens and scores the result.
- A game pack covers one game. Its bridge reaches into the game, and its adapter connects that bridge to the core. It also has the game's maps and facts about the game.

The first pack is for Mindustry, Anuke's open-source tower-defence and factory game. In the plan, a small plugin runs on a Mindustry server with no graphics, called a headless server. Whenever the agent asks, it returns the game's state: units, enemy waves, buildings, resources and core health. It also applies the agent's commands, such as "place a turret here". A Python agent talks to the plugin over a local socket.

The game waits while the agent decides. Then it runs a set number of ticks and waits again. A tick is one fixed step of game time, 1/60 of a second. The plugin also removes the server's wait between ticks, so they run back to back.

## Is this for you?

- You want an agent that plays from the game's full state, such as every unit, wave and building, instead of screen pixels.
- You want to add another game later. The plan is that you write a pack and reuse the run loop, records and scoring.
- You want to study how an agent defends against Mindustry's enemy waves, with every run recorded.

## Documentation

| Doc | What it covers |
|---|---|
| [Architecture](docs/design/architecture.md) | What belongs in the core and what belongs in a game pack, with examples |
| [Mindustry bridge](docs/design/mindustry-bridge.md) | The planned plugin and socket protocol for the Mindustry pack |
| [Decisions](docs/decisions/) | One record per settled decision, such as how each folder is licensed |
| [Roadmap](ROADMAP.md) | The large pieces of work, in order |
| [Backlog](BACKLOG.md) | Open work and the next step |
| [Contributor guide](AGENTS.md) | Setup, checks and conventions for people and coding agents |

## Licensing

bulwark is licensed by folder. Each game pack takes the licence its game requires.

| Folder | Licence |
|---|---|
| Everything outside `games/`, including `core/` | [MIT](LICENSES/MIT.txt) |
| `games/mindustry/` | [GPL-3.0-or-later](LICENSES/GPL-3.0-or-later.txt) |

The Mindustry pack is GPL because its planned server plugin links Mindustry, which is GPL-3.0. The reasons for licensing by folder are in [decision 0001](docs/decisions/0001-license-by-folder-mit-core-and-per-game-packs.md). [`REUSE.toml`](REUSE.toml) records the licence of every file, following the [REUSE](https://reuse.software) standard.

Copyright (C) 2026 kphutt.

## Mindustry

Mindustry is by Anuke and is licensed under GPL-3.0. Its source is at <https://github.com/Anuken/Mindustry>. bulwark is not affiliated with or endorsed by Anuke.
