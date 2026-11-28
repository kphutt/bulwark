---
type: orientation
status: active
created: 2026-11-10
---

# core

The game-agnostic core: the run loop, the adapter interface, run records, the event log, scoring and storage. So far it holds only an empty package, `bulwark_core`, and a test that checks it imports no game pack.

Code here works for any game and never names one game's things. The line between the core and a game pack is in [the architecture doc](../docs/design/architecture.md). This folder is under MIT.
