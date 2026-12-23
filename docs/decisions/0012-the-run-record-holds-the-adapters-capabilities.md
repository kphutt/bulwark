---
type: record
status: active
created: 2026-12-22
---

# The run record holds the adapter's capabilities, as version 2 of the record

## Status

Accepted

## Context

An adapter reports three capabilities: whether the game can pause, whether every step is the same length, and whether a seeded run repeats. The run loop reads them before `reset`, to refuse a game that cannot pause. It then dropped them, so a run folder did not say what the adapter could do.

That leaves a gap for anyone who reads the folder later. [Decision 0004](0004-a-json-run-record-and-a-json-lines-event-log.md) says a repeat gives the same outcome only when the game reports the seeded capability. Mindustry first reported that a seeded run does not repeat, and reported yes only after a fix. So two runs of one pack can differ in what a replay was expected to do, and the record did not show it.

Decision 0004 also sets how a file changes. A new field adds 1 to the file's version, the writer writes only the newest version, readers are strict, and every version `main` has written stays readable. This record applies those rules and does not change them.

Two choices were open: where the capabilities go, and what a reader gives for a version 1 record, which has none.

## Decision

`run.json` moves to `bulwark-run/2`. It holds every field of version 1, unchanged, and one more required field, `capabilities`:

| Field | Type | What it holds |
|---|---|---|
| `can_pause` | boolean | The game waits between calls |
| `fixed_step` | boolean | Every step is the same length of game time |
| `seeded` | string | `"yes"`, `"no"` or `"unmeasured"`: whether a seeded run repeats, as measured |

```json
"capabilities": {"can_pause": true, "fixed_step": true, "seeded": "yes"}
```

- The values are the ones the adapter reported to the run loop before `reset`. The loop asks once, and records that answer.
- All three fields are required. The reader refuses a missing field, an unknown field and a value outside the table.
- A `bulwark-run/1` record still reads, with the version 1 rules. Its `RunRecord.capabilities` is `None`, which means the record does not say. A version 1 record that has a `capabilities` field is refused, because version 1 does not define one.
- The writer refuses a record with no capabilities, so `None` only ever comes from a version 1 file.

## Rejected

- **Inside `settings`.** The record's `settings` are inputs, and a repeat of the run passes them in again. A capability is what the adapter reports about itself. The core's reader takes any JSON object as `settings`, so it would not check the three values there either.
- **In the event log.** It would be a new version of the log for a fact that is known before the first event, when the record is written.
- **A default for version 1 records.** `"unmeasured"` looks harmless, but it claims the pack had not measured, and `can_pause` has no such value at all. Taking the values from today's adapter would describe today's code, not the code that ran.

## Choices

- 2026-12-22. Decision: the capabilities are a required top-level field of `run.json`, in `bulwark-run/2`. Data: decision 0004 makes any new field a new version, and `run_episode` holds all three values before it writes the record. Cost accepted: a checkout from before this change refuses a version 2 record. Revisit: when the adapter interface gains or loses a capability, which is version 3.
- 2026-12-22. Decision: a version 1 record reads with `capabilities` as `None`. Data: a version 1 file has no field that holds or implies any of the three values. Cost accepted: code that reads the field must handle `None`. Revisit: if a new decision drops the version 1 reader.

## Consequences

- A person or a tool can tell from a run folder alone whether the adapter said a replay could be expected to match.
- Replay does not change. It still asks the adapter it is given for its capabilities, because that adapter is the one that must repeat the run. Comparing two runs does not read the field.
- A new capability in the adapter interface is a new version of the record.
