---
type: orientation
status: active
created: 2026-11-10
---

# core

The game-agnostic core. It holds the adapter interface, the adapter lookup, the agent interface and the run loop, the run records, the event log, replay and scoring:

- `bulwark_core.adapter` defines the adapter interface every game pack provides: `capabilities`, `reset`, `observe`, `act` and `step`, and the values they return. [The architecture doc](../docs/design/architecture.md#the-adapter-interface) explains it.
- `bulwark_core.loop` defines the agent interface, `decide`, and runs one episode of a game through its adapter with `run_episode`, scoring it with the pack's scorer and recording the run when asked. [The architecture doc](../docs/design/architecture.md#the-run-loop) explains it.
- `bulwark_core.lookup` finds a game pack's adapter class by its game's name. [The architecture doc](../docs/design/architecture.md#finding-and-building-an-adapter) explains it.
- `bulwark_core.runs` gives each run its own folder under `runs/` and writes and reads the run record, `run.json`, in the format [decision 0004](../docs/decisions/0004-a-json-run-record-and-a-json-lines-event-log.md) sets. It writes version 2 of the record, which also holds the adapter's capabilities, as [decision 0012](../docs/decisions/0012-the-run-record-holds-the-adapters-capabilities.md) sets, and still reads version 1.
- `bulwark_core.code_state` reads the checkout's commit and builds the patch of uncommitted changes that goes in `code.diff`.
- `bulwark_core.events` appends and reads the event log, `events.jsonl`, in the same decision's format. It stores each observation and action as bytes, as text, base64 or a blob file, and never reads inside them. A reader drops and reports a torn last line, and refuses anything else that is wrong. It writes version 2 of the log, whose `end` entry holds the scores and the outcome, and still reads version 1.
- `bulwark_core.replay` sends a recorded run's logged actions again and checks that every observation matches. [The architecture doc](../docs/design/architecture.md#replaying-a-run) explains it.
- `bulwark_core.scoring` defines the scorer a pack provides, and compares two run folders with `compare_runs`: on the outcome first, then on each score in the pack's order, as [decision 0007](../docs/decisions/0007-a-pack-declares-ranked-scores-and-runs-compare-on-outcome-then-scores.md) sets. `python -m bulwark_core.scoring <a> <b>` does it from a terminal.

A test checks that the core imports no game pack.

Code here works for any game and never names one game's things. The line between the core and a game pack is in [the architecture doc](../docs/design/architecture.md). This folder is under MIT.
