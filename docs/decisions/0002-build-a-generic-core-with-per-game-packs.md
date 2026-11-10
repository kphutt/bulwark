---
type: record
status: active
created: 2026-11-10
---

# Build a generic core with per-game packs

## Status

Accepted

## Context

bulwark began as an agent that plays Mindustry. Much of what such an agent needs has nothing to do with Mindustry. A run loop, run records, an event log, scoring and storage look the same for any game. The parts that differ are how the agent reaches the game, what it can see, what it can do and what it knows.

The goal is a clear line between the parts every game can reuse and the parts that belong to one game. Three options were weighed.

### Option A: a Mindustry-only agent

- No interface to design, so work on the agent starts at once.
- Mindustry terms spread through the run loop and the records, so a second game means a rewrite.
- Nothing forces a decision about what is general and what is not.

### Option B: a generic core with one pack per game

- The core contains the run loop, the adapter interface, run records, the event log, scoring and storage.
- Each game pack contains its adapter, its bridge into the game, its maps and its game knowledge.
- The interface every game provides follows the reset, observe, act and step shape that agent environments commonly use.
- A pack reports its game's capabilities. Examples: whether it can pause, whether it can skip the frame wait, and whether it shows full state.
- The cost is an interface to design before a second game exists to test it.

### Option C: a generic core designed for many games up front

- Survey several games first and design the core to fit all of them.
- Every shape in the core would rest on games nobody has built a pack for.

## Decision

We will build a generic core with one pack per game, as Option B describes. Mindustry is the first pack.

To keep the cost of Option B down, the interface starts as a sketch in `docs/design/architecture.md`. The first Mindustry bridge proof tests that sketch before the interface is fixed in code. Code starts in a pack and moves to the core only when a second pack needs it.

## Consequences

- The repo has a `core/` folder and a `games/` folder with one subfolder per game.
- The core never imports a pack, and never names a game's things, such as turrets or waves.
- The run loop supports games that cannot pause as well as games that can.
- The first version of the core interface will change once a second game is added. That is expected, not a failure.
- License terms follow from the split. The core and each pack can use different licenses, as [decision 0001](0001-license-by-folder-mit-core-and-per-game-packs.md) records.
