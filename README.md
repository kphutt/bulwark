# bulwark

A framework for AI agents that play games, starting with Mindustry.

The Mindustry pack works end to end. A plugin on a headless Mindustry server lets a Python program reset a seeded game, step it, read its units, waves, buildings and core, and build real blocks. bulwark's core runs an agent against that server, records the run as it happens and scores it at the end. It can also replay the recorded actions, to check that the observations, results and ending match the log. A scripted baseline agent is included: on the map Maze at seed 0 it ran 9 waves before the core fell, in the one run measured. There is no language-model player yet, and no command that runs an agent. To run the scripted agent today, [start a server](games/mindustry/README.md#start-a-server), then call `run_episode` from Python as [its test](games/mindustry/adapter/tests/test_agents_integration.py) does.

## What it is

bulwark has two parts: a core shared by every game, and one pack per game.

- The core holds no game-specific code, so it is meant to work for any game that can pause between decisions. Only Mindustry has tested it. It asks the agent for actions, sends them to the game, records what happens and scores the result.
- A game pack covers one game. It has a bridge that talks to the game and an adapter that connects the bridge to the core. It can also hold maps and game data, such as building costs. The Mindustry pack has neither yet, and loads the game's built-in maps by name.

The first pack is for Mindustry, Anuke's open-source tower-defense and factory game. A small plugin runs on a Mindustry server with no graphics, called a headless server. Whenever the agent asks, it returns the game's state: units, enemy waves, buildings, resources and the health of the base the agent defends. It also applies the agent's commands: place, remove and rotate a block. A Python adapter talks to the plugin over a local socket. The [protocol reference](games/mindustry/protocol.md) lists every message.

The game waits while the agent decides. Then it runs a set number of ticks, each a fixed 1/60 of a second of game time, and waits again. The plugin also removes the server's wait between ticks, so they run back to back. On the map Fork with the wave timer off and nothing built, one desktop CPU ran about 72,000 ticks per second. A whole game is slower. The scripted agent's game on Maze, at 600 ticks per decision, took about 7.8 seconds, or about 9,400 ticks per second, with its observations, actions and waits counted. The [proof results](docs/design/mindustry-bridge.md#proof-results) in the bridge doc give the method and limits.

## What a run gives you

- A run folder: the settings, a log of every observation and action, and the code state the run came from.
- Scores and an outcome. The Mindustry scores are `waves_run` and `core_health`.
- A replay. The core sends the logged actions to a fresh game, and every observation must match the log.
- A comparison of two runs, on the outcome first and then on each score. [The architecture doc](docs/design/architecture.md#comparing-two-runs) has the command.
- Repeatable runs on what was tested. Mindustry's own order for handling neighbouring buildings changes from run to run, so the plugin changes it to a fixed order, by position. With that, on Fork, a run with drills, merging belts and routers feeding guns matched its replay 30 times out of 30. On Maze at seed 0, all 66 pairs of scripted runs matched. A longer run of 8 waves matched 6 out of 6. Not shown to repeat: big factories, power or liquids through waves, and other machines. The [bridge doc](docs/design/mindustry-bridge.md#what-a-run-can-rely-on) has the limits.

The 9 waves are one map and one seed. An agent that sends no actions runs 2 on Maze. The [pack README](games/mindustry/README.md#the-scripted-agent) has the settings.

Not built yet: a language-model player, a command that runs an agent, enemy paths in the observation, game knowledge such as block costs, and a second game pack.

## Is this for you?

- You want an agent that plays from game data, such as every unit, wave and building, instead of screen pixels.
- You want to add another game later. The core is written to be reused, but only the Mindustry pack exists, so how well it carries over is untested.
- You want to study how an agent defends against Mindustry's enemy waves, with every run recorded and replayable.

## Documentation

| Doc | What it covers |
|---|---|
| [Architecture](docs/design/architecture.md) | What belongs in the core and what belongs in a game pack, with examples |
| [Mindustry pack](games/mindustry/README.md) | The launcher, the plugin, the adapter and the scripted agent, with how to run the tests |
| [Protocol reference](games/mindustry/protocol.md) | The messages the plugin answers over the socket |
| [Mindustry bridge](docs/design/mindustry-bridge.md) | How the plugin controls time, seeding and building, and the [proof results](docs/design/mindustry-bridge.md#proof-results) |
| [Project metrics](docs/design/project-metrics.md) | The two numbers that will steer the project, and the plan to measure them |
| [Decisions](docs/decisions/) | One record per settled decision, such as how each folder is licensed |
| [Roadmap](ROADMAP.md) | What works today, and what comes next |
| [Backlog](bulwark-backlog.md) | Open work and the next step. Closed work is in the [archive](bulwark-archive.md), and facts git can't show are in the [notes](bulwark-notes.md) |
| [Contributor guide](AGENTS.md) | Setup, checks and conventions for people and coding agents |

## Licensing

bulwark is licensed by folder. Each game pack has its own license, set by how it connects to its game.

| Folder | License |
|---|---|
| Everything outside `games/`, including `core/` | [MIT](LICENSES/MIT.txt) |
| `games/mindustry/` | [GPL-3.0-or-later](LICENSES/GPL-3.0-or-later.txt) |

The Mindustry pack is GPL because its server plugin links Mindustry, which is GPL-3.0. The reasons for licensing by folder are in [decision 0001](docs/decisions/0001-license-by-folder-mit-core-and-per-game-packs.md). [`REUSE.toml`](REUSE.toml) records the license of every file, following the [REUSE](https://reuse.software) standard.

Copyright (C) 2026 kphutt.

## Mindustry

Mindustry is by Anuke and is licensed under GPL-3.0. Its source is at <https://github.com/Anuken/Mindustry>. bulwark is not affiliated with or endorsed by Anuke.
