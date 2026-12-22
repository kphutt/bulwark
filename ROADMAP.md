---
type: reference
status: active
created: 2026-11-10
---

# Roadmap

The large pieces of work, in the order they are planned. Open work and the next step live in [bulwark-backlog.md](bulwark-backlog.md).

1. The core adapter interface. The reset, observe, act and step methods, and the capabilities a game reports. It is sketched in [the architecture doc](docs/design/architecture.md), tested by the Mindustry bridge proof, then written in code.
2. The Mindustry bridge. A headless-server plugin and a Python adapter that pause the game, step it a set number of ticks, read full state and apply real construction. The design is in [the bridge doc](docs/design/mindustry-bridge.md).
3. The core run loop, run records and event log. Every run is repeatable from its record, and every step is logged.
4. Scoring and outcomes. Each pack supplies its scores, and the core compares runs on them.
5. A first Mindustry agent. A scripted agent that survives early waves, as a baseline for every agent after it.
6. A second game pack. It tests which parts of the core are truly general, and moves shared code out of the Mindustry pack.
