---
type: orientation
status: active
created: 2026-11-10
---

# core

The game-agnostic core: the run loop, the adapter interface, run records, the event log, scoring and storage. So far it holds the run records and nothing else:

- `bulwark_core.runs` gives each run its own folder under `runs/` and writes and reads the run record, `run.json`, in the format [decision 0004](../docs/decisions/0004-a-json-run-record-and-a-json-lines-event-log.md) sets.
- `bulwark_core.code_state` reads the checkout's commit and builds the patch of uncommitted changes that goes in `code.diff`.

The event log is not written yet. A test checks that the core imports no game pack.

Code here works for any game and never names one game's things. The line between the core and a game pack is in [the architecture doc](../docs/design/architecture.md). This folder is under MIT.
