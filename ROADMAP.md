---
type: reference
status: active
created: 2026-11-10
---

# Roadmap

What works today, and what comes next. Open work and the next step live in [bulwark-backlog.md](bulwark-backlog.md).

## Built

- The core adapter interface. Four methods run a game: `reset`, `observe`, `act` and `step`. A fifth, `capabilities`, reports what the game supports, such as pausing. [The architecture doc](docs/design/architecture.md) describes the interface.
- The Mindustry bridge. A plugin on a headless server and a Python adapter control the game. They pause it, step it a set number of ticks, read its state, and place, remove and rotate real blocks. The design is in [the bridge doc](docs/design/mindustry-bridge.md).
- The core run loop, run records, event log and replay. A replay sends the logged actions to a fresh game and compares every observation with the log.
- Scoring and outcomes. The core compares two runs by outcome first, then by the scores the game pack defines.
- A first Mindustry agent. A scripted agent gives a baseline to compare new agents with. It knows where to build on one map, Maze.

## Still to build

The agent driven by a language model comes next, and the second game pack comes last. The order of the two between them isn't decided yet.

- A first agent driven by a language model.
- A command that runs an agent, records the run and prints its score.
- Richer observations and commands for Mindustry: enemy paths, a command that sets a block's options, and game facts such as block costs.
- A second game pack. It will show how well the core works for another game. Code in the Mindustry pack that both packs need will move into the core.
