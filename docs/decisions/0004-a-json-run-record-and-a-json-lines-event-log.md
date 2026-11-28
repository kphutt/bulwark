---
type: record
status: active
created: 2026-11-28
---

# A JSON run record and a JSON Lines event log, with opaque payloads

## Status

Accepted

## Context

Every run writes files under `runs/`. Two of them matter to every game: the run record, which says what was run, and the event log, which says what happened. Every run ever recorded depends on their format, so a change later means versioning and reading old runs. This record settles the format before the first writer exists.

The [architecture doc](../design/architecture.md) and the backlog set five rules.

- **The run record holds six fields:** game, pack version, map, seed, settings and code commit.
- **The event log is append-only.** An entry, once written, never changes.
- **The core does not read inside observations and actions.** They are data in the pack's schema. The core stores them and hands them back.
- **Every run must be repeatable from its record.** The record holds every input needed to start the same run again.
- **An observation read back from the log is the same bytes that went in.** The test for writing the event log checks this byte for byte.

Three facts from earlier decisions and plans shape the answer.

- The run loop finds a pack by entry point, and the lookup returns the pack's distribution name and version ([decision 0003](0003-a-uv-workspace-with-one-member-per-license-folder.md)). The run record stores both.
- The Mindustry bridge sends observations as UTF-8 JSON bodies of up to 16 MiB ([protocol reference](../../games/mindustry/protocol.md)). A planned map grid would travel inside the JSON as base64. A later pack that sees only screen pixels would send bytes that are not text at all.
- The planned Mindustry launcher pins the server version and the server jar's SHA-256 in its own code. So a commit of this repo fixes the game build as well as bulwark's code.

Five edges need a firm answer, because each one is hard to change once runs exist.

1. What a reader does with a half-written last line after a crash.
2. Whether a large or binary observation lives in the log line or in a file beside it.
3. How the record captures a working tree with changes nobody has committed.
4. How a reader handles a format version it does not know.
5. How the core can store an observation without reading inside it and still give back the exact bytes.

### Tested on the real tools

Two checks ran on git 2.42 and Python 3.13.

- **A dirty working tree, captured as one patch.** A scratch repo had a staged change, an unstaged change, a new untracked file, a binary file and an ignored `runs/` folder. A temporary index seeded from `HEAD` (`GIT_INDEX_FILE=<tmp> git read-tree HEAD`, then `git add -A`, then `git diff-index --cached --binary -p HEAD`) produced one patch with the changed files and not the ignored folder. The real index was unchanged afterwards. A fresh clone checked out at the same commit, then `git apply --binary` of that patch, gave byte-identical files, the binary one included. The same check, with `diff.external`, `diff.noprefix` and a `textconv` driver all set, showed why the command must be the plumbing one: `git diff --cached` wrote an empty patch, while `git diff-index` still wrote one that applied.
- **Text inside a JSON string.** A UTF-8 body holding quotes, a backslash, a tab, a newline, an accented letter, an emoji and the character U+2028 was stored as a JSON string and read back. Encoding the string to UTF-8 again gave the original bytes. The written line held no raw newline byte, because JSON escapes control characters. Python's `str.splitlines()` split that line in two at U+2028, but splitting the raw bytes on `\n` did not.

### The event log: options

#### Option A: JSON Lines

One JSON object per line, UTF-8, each line ending in `\n`. The JSON Lines page describes this format and calls it "a great format for log files".

- Appending is one write at the end of the file. Nothing earlier is touched, so append-only holds by construction.
- Any language reads it with its standard JSON library. People read it with a text editor, `grep` and `jq`.
- A torn last line shows itself. RFC 7464, which defines a close relative, uses the trailing newline as a "canary" to detect a truncated value, and tells parsers to drop a value cut off that way rather than stop.
- The cost: binary data has to be encoded as text, and every line repeats its field names.

#### Option B: MCAP

MCAP is a binary container for timestamped messages, built for robot logs. Each message is opaque bytes on a channel, and the channel names the message's encoding and schema. That is the same split this record wants: the container frames the bytes and never reads them.

- It handles binary data with no overhead, and it has indexes and compression.
- It needs a library to read or write, and no plain tool can open it.
- Its model is publish and subscribe, with a timestamp per message. Bulwark counts steps, not time, and has one writer.

#### Option C: HDF5 or Arrow arrays, as in Minari and D4RL

D4RL hands back each dataset as arrays: `observations`, `actions`, `rewards`, `terminals` and `timeouts`, one row per step. Minari, which replaced it, stores episodes in HDF5 or Arrow files, and its metadata records the observation and action spaces.

- Arrays suit training on a finished dataset.
- To lay out an array, the writer must know each observation's shape and type. Minari lists the spaces it supports. That is reading inside the observation, which the core must not do. A Mindustry observation is a nested JSON object whose size changes every step.

#### Option D: SQLite

- SQLite survives a crash by design, and one file can be queried.
- The file can be updated in place, so append-only would be a rule in code, not a property of the format. It needs a table schema, and it cannot be read without a SQLite library.

#### Replay formats from real games

- **StarCraft II** replays hold only the players' input. Blizzard's documentation says the game "uses a deterministic game simulation" and that playing a replay back needs "the exact same version" of the game. Its replay decoder, s2protocol, picks a decoder module by the replay's base build number.
- **Dota 2** replays start with a fixed magic string, then a run of messages. Each message is a kind, a tick, a size, then that many bytes of protocol buffer data. The container frames the bytes, and the game's own message definitions decode them. The header carries a network protocol version.

Both keep the frame apart from the payload, and both tie a recording to the exact game version that made it. Bulwark's repeat rule needs the second idea as much as the first.

### Payloads: options

How an entry holds one observation or one action.

- **As a JSON value inside the line.** It is the most readable, and adds no bytes. But the core would have to parse the pack's bytes to embed them, and write them back out, which changes key order, spacing and number formats. The bytes would not survive. Binary data would still need another path.
- **As a JSON string holding the text.** The core decodes the bytes as UTF-8 and stores the string. It never parses the JSON inside. Reading back and encoding to UTF-8 gives the same bytes, as tested above. Escaping adds some size, mostly a backslash before each quote.
- **Always as base64.** It handles any bytes, but adds a third to every payload and makes the log unreadable by eye.

### Large payloads: options

- **Always inline.** A 16 MiB observation would become a 16 MiB line, and a few of them would make the log hard to open in an editor or `grep`.
- **Always in a side file.** Every step would create files, often thousands per run.
- **Inline up to a limit, a side file above it.** Git LFS does this for large files in git: the tracked file is a small pointer holding `oid sha256:<hash>` and `size`, and the bytes live in a store keyed by that hash. Keying by hash also stores a repeated payload, such as an unchanged map grid, once.

### A dirty working tree: options

- **Refuse to run.** It is strict, but it forces a commit before every experiment.
- **Record only a dirty flag.** MLflow records `mlflow.source.git.commit` as a tag and nothing about local changes. The run is then not repeatable.
- **Save the changes as a patch.** Weights & Biases saves a `diff.patch` of the changes not yet committed, relative to `HEAD`, beside the run. Its documentation describes staged and unstaged changes, and says nothing of new files git does not yet track. The temporary-index method tested above covers those too, without touching the real index.

### Unknown format versions: options

- **Read what you can, ignore the rest.** MCAP keeps a major version byte in its magic, and within one major version readers "should ignore any unknown fields". That suits a format with many independent writers.
- **Refuse what you do not know.** s2protocol finds no decoder module for a build it does not have, and stops. That suits a format where one project writes every file, and a new version ships with its reader.

## Decision

Each run writes a JSON run record, `run.json`, and a JSON Lines event log, `events.jsonl`. Payloads are stored as text or base64 inside a line, or in a side file named by its SHA-256 when they are over 1 MiB. Uncommitted changes are saved as `code.diff`. Each file carries its own format version, and a reader refuses any version it does not know.

### The run folder

```text
runs/
  20261128-213455-3fa9c1/        one folder per run, named by the run id
    run.json                     the run record
    events.jsonl                 the event log
    code.diff                    only when the working tree had changes
    blobs/                       only when a payload was over 1 MiB
      <64 hex digits>            one file per distinct large payload
```

- The run id is the UTC start time as `YYYYMMDD-HHMMSS`, a hyphen, and 6 random lowercase hex digits. Ids sort by start time.
- The writer creates the folder with an exclusive create. If the folder exists, it refuses, and it never writes into an existing run.
- A folder with no `run.json` is not a run. A reader skips it and says so.
- Every file is UTF-8 with no byte order mark, and lines end in `\n` alone.
- The order of writing is: the folder, then `code.diff` if needed, then `run.json`, then the first line of `events.jsonl`, then the entries.

### `run.json`: the run record

One JSON object, written once at the start of the run and never changed. The writer writes it to `run.json.tmp` and renames it to `run.json`, so a crash leaves no half-written record.

| Field | Type | What it holds |
|---|---|---|
| `format` | string | Always `"bulwark-run/1"` for this version |
| `run` | string | The run id, the same as the folder name |
| `game` | string | The game's short name, the entry point name the run looked up, such as `"mindustry"` |
| `pack` | object | `name` and `version` of the pack's distribution, from the entry point lookup, such as `{"name": "bulwark-mindustry", "version": "0.1.0"}` |
| `core` | object | `name` and `version` of the core's distribution, in the same shape |
| `map` | string | The map's name, as the pack defines it |
| `seed` | integer | The run's seed, from 0 to 2^53 − 1 |
| `settings` | object | Every other run setting, with defaults already filled in |
| `code` | object | `commit` and `diff`, described below |

All fields are required. `code` has two:

| Field | Type | What it holds |
|---|---|---|
| `commit` | string | The 40-hex-digit commit of the checkout the run came from |
| `diff` | object or null | `null` when the patch below is empty, so the tree matched the commit. Otherwise `{"path": "code.diff", "sha256": "<64 hex digits>"}` |

```json
{
  "format": "bulwark-run/1",
  "run": "20261128-213455-3fa9c1",
  "game": "mindustry",
  "pack": {"name": "bulwark-mindustry", "version": "0.1.0"},
  "core": {"name": "bulwark-core", "version": "0.1.0"},
  "map": "groundZero",
  "seed": 42,
  "settings": {"steps_per_decision": 60, "max_steps": 36000},
  "code": {"commit": "3f5a9c1e8b2d4f60718293a4b5c6d7e8f9012345", "diff": null}
}
```

The settings shown are only an illustration. The settings themselves belong to later work.

Rules for the fields:

- **Settings are resolved.** The record holds the value each setting had, not only the ones a person typed. A changed default then cannot change what an old record means. `game`, `map` and `seed` sit at the top level and are not repeated inside `settings`. The agent's configuration, such as which policy or model it uses, is a setting.
- **No secrets.** A run record must be safe to share. A setting may name the environment variable that holds a key, never the key itself. This covers `run.json` only. `code.diff` holds every file git does not ignore, new untracked files included, so check it before sharing a run folder.
- **The seed fits 53 bits.** RFC 8259 warns that JSON numbers outside ±(2^53 − 1) may not read back the same in every tool. A pack that needs a wider seed derives it from this one.
- **The commit comes from the run's entry.** The command that starts a run reads the checkout's state. The core's writer takes the values it is given, so tests can pass their own. A run started outside a git checkout stops before it starts, because it would not be repeatable.

### `code.diff`: uncommitted changes

The run's entry builds one binary git patch of every change since `HEAD`, using a temporary index so the real index is left alone:

```sh
GIT_INDEX_FILE=<tmp> git read-tree HEAD
GIT_INDEX_FILE=<tmp> git add -A
GIT_INDEX_FILE=<tmp> git diff-index --cached --binary -p HEAD
```

The last command is `git diff-index`, a plumbing command, not `git diff`. `git diff` follows the user's diff settings. With an external diff tool set it writes an empty patch, which would mark a dirty tree as clean, and with `diff.noprefix` or a `textconv` driver it writes a patch that does not apply. `git diff-index` ignores those settings.

When the patch is not empty, the entry writes it to `code.diff`. An empty patch is the one test for a clean tree: there is no separate flag, so the record cannot say a tree was dirty and hold no patch. The patch holds staged changes, unstaged changes and new files git does not track yet. Files the repo ignores, such as `runs/`, stay out. The record stores the patch's SHA-256, so a reader can check it was not changed. The entry runs these commands through Python's `subprocess`, with `GIT_INDEX_FILE` set in the child's environment.

### Repeating a run

1. Check out `code.commit`. If `code.diff` is set, check its SHA-256, then apply it with `git apply --binary`.
2. Run `uv sync`. The lock file at that commit pins every dependency, and the same commit pins the game build, as the planned Mindustry launcher does.
3. Check that the installed core and pack have the names and versions in the record. A mismatch stops the run.
4. Start a run with the record's `game`, `map`, `seed` and `settings`.

This gives the same inputs. It gives the same outcome only when the game reports the seeded capability and the agent is deterministic. A model behind a remote service is usually not. The old run's event log is then the record of what happened, and a new run is compared against it. A comparison ignores the header's `run` id and every entry's `t`, because both differ between any two runs.

### `events.jsonl`: the event log

A JSON Lines file. The first line is a header. Every later line is one entry.

The header:

```json
{"format": "bulwark-events/1", "run": "20261128-213455-3fa9c1"}
```

Every entry has these fields:

| Field | Type | What it holds |
|---|---|---|
| `seq` | integer | The entry's place in the log. The first entry is 0, and each next one adds 1 |
| `step` | integer | How many steps the run had advanced when the entry was written |
| `t` | number | Seconds since the run started, from the host's monotonic clock. It is for people reading the log, and never an input to a repeat. It is not a game-time unit, so it does not break the architecture doc's rule that the core counts steps and never seconds |
| `kind` | string | One of the kinds below |

The kinds, and the fields each one adds:

| `kind` | Written when | Added fields |
|---|---|---|
| `reset` | The core called the adapter's `reset` | none. The inputs are in `run.json` |
| `observation` | The adapter returned an observation | `data`: one payload |
| `actions` | Just before the core sends a list of actions | `data`: a list of payloads, one per action, in the order sent |
| `results` | The adapter returned the results of `act` | `results`: a list, one per action, in the same order |
| `step` | The adapter's `step` returned | `count`: the number of steps asked for. The entry's `step` already includes them |
| `end` | The run finished | `reason` and `message`, described below |

- An item in `results` is `{"status": "accepted"}`, or `{"status": "refused", "reason": <string or null>}`. The reason is the pack's text, stored as given.
- In `end`, `reason` is `"done"` when the episode ended, `"stopped"` when a limit or a person stopped the run, and `"error"` when the run failed. `message` is one sentence or `null`.
- The outcome and its scores are not in this version. Their shape is open work. When it is settled, adding them is a new version of the log.
- `actions` is written before the actions go out, so a crash during `act` still shows what was sent.

A short run:

```json
{"format":"bulwark-events/1","run":"20261128-213455-3fa9c1"}
{"seq":0,"step":0,"t":0.0,"kind":"reset"}
{"seq":1,"step":0,"t":0.41,"kind":"observation","data":{"text":"{\"wave\":1}"}}
{"seq":2,"step":0,"t":0.43,"kind":"actions","data":[{"text":"{\"place\":\"duo\"}"}]}
{"seq":3,"step":0,"t":0.45,"kind":"results","results":[{"status":"refused","reason":"Not enough copper."}]}
{"seq":4,"step":60,"t":0.52,"kind":"step","count":60}
{"seq":5,"step":60,"t":0.52,"kind":"end","reason":"stopped","message":null}
```

The game words inside the payloads are the pack's. The core sees only strings.

### Payloads: opaque data

The adapter hands the core each observation, and each action, as bytes. The core never parses them. A payload is a JSON object with exactly one of three forms, chosen by fixed rules so the same bytes always give the same entry:

| Form | When | Fields |
|---|---|---|
| Text | The bytes are 1 MiB or less, and valid UTF-8 | `text`: the bytes decoded as UTF-8 |
| Base64 | The bytes are 1 MiB or less, and not valid UTF-8 | `base64`: the bytes in standard base64, with padding |
| Blob | The bytes are over 1 MiB (1,048,576 bytes) | `blob`: `"sha256:<64 hex digits>"`, and `size`: the length in bytes |

- Checking that bytes are valid UTF-8 is a check on bytes, not on the pack's schema. The core still knows nothing of what the text says.
- Reading back: text is encoded to UTF-8, base64 is decoded, and a blob is read from its file. Each gives the original bytes.
- What the bytes mean is set by the pack. The pack's name and version in `run.json` say which schema to decode them with, as Dota 2's message kind names the protocol buffer that decodes a message.
- How the agent gets a decoded observation is the adapter interface's concern, not the log's.

A blob lives at `blobs/<hex>`, where `<hex>` is the SHA-256 of its bytes, and the file holds the bytes exactly. The writer writes it to `blobs/<hex>.tmp`, then renames it. If `blobs/<hex>` already exists, the writer skips it, because the same hash means the same bytes. The blob is always in place before the entry that names it, so no complete entry points at a missing file. A reader checks a blob's size and hash before it returns the bytes, and a mismatch is an error.

### Writing and reading the log

- **Encoding a line.** The writer encodes each entry with `json.dumps(entry, ensure_ascii=False, separators=(",", ":"), allow_nan=False)`, then adds `\n`. JSON escapes every control character inside strings, so a line never holds a raw newline byte. The example above shows the compact form.
- **Appending.** The file is opened in binary append mode. Each line goes out in one write, then a flush to the operating system. If the bulwark process crashes, nothing it wrote is lost. If the machine loses power, the last lines may be lost or torn. The writer calls `fsync` after the `end` entry, and closes the file.
- **Splitting lines.** A reader splits the file's bytes on `\n` only. It never uses a text-mode line splitter, because Python's `str.splitlines()` also splits on U+2028 and other characters that may appear inside a string.
- **A half-written last line.** Bytes after the last `\n` are a torn tail. The reader drops them and reports how many bytes it dropped. Every entry is an object, and the trailing `\n` marks its end, as in RFC 7464. A cut-off entry therefore never passes for a whole one.
- **Anything else wrong is an error.** A complete line that is not valid JSON, an entry that breaks the rules for its version, or a `seq` that does not count up by one stops the reader, which names the file and the line.
- **A log with no `end`.** The run stopped without finishing, most likely in a crash. The reader returns the entries it has and reports the run as incomplete.
- **A log with no complete header line.** The run wrote no entries. The reader reports an empty, incomplete log.
- **No repairs.** Nothing ever truncates or rewrites a log, even a torn one. A crashed run's folder stays as the crash left it, and a new run gets a new folder.

### Versions

- `run.json` and `events.jsonl` each carry their own version, in the `format` field of the record and of the header. The value is the file's name, a slash, and a whole number, such as `bulwark-run/1`. Each file can be read alone.
- **Every change to what a file holds adds 1 to its version.** That includes a new field, a removed field, a new kind, a new payload form, or a field whose meaning changes. A change to `code.diff`'s method or to the blob layout bumps the record's or the log's version, whichever names it.
- **Readers are strict.** A field or kind the version does not define is an error, not something to skip. Only this repo writes these files, and a reader ships in the same change as each new version, so a strict reader costs nothing and catches a writer that changed the shape without a bump.
- **An unknown version stops the reader.** It names the file, the value it found, and the versions it reads, and tells the person to update bulwark. It never tries a best-effort read. A `format` whose name is not `bulwark-run` or `bulwark-events` means the file is not a bulwark file, and gets the same treatment.
- **Old versions stay readable.** The core keeps a reader for every version any commit on `main` has written. Writers write only the newest version. Old files are never rewritten to a newer version. Dropping a reader needs a new decision record.

## Consequences

- The run-folder code writes the folder, `run.json` and `code.diff` as set here. Its tests show a record keeps all six fields through a write and a read, two runs get separate folders, and writing into an existing folder is refused.
- The event-log code writes `events.jsonl` and `blobs/` as set here. Its tests show entries read back in the order written, an append leaves earlier bytes unchanged, a torn last line is dropped and reported, and an observation round-trips byte for byte in each of the three payload forms.
- The adapter interface must hand the core observations and actions as bytes. A pack that works with Python objects encodes them itself. The core never picks an encoding for a pack's data.
- A pack must pin its game build in code, as the planned Mindustry launcher does, so the commit fixes it. A pack whose game build cannot be pinned that way needs a new field in the record, which is a new record version.
- A run needs a git checkout. Running from an installed release would need another way to name the code, and that needs a new decision.
- Text payloads cost some size to escaping, and base64 payloads cost a third more than their bytes. The 1 MiB limit keeps lines short enough for a text editor and `grep`. Reading a payload's contents with `jq` needs `fromjson` on the `text` field.
- The outcome and scores are not in the log yet. Adding them makes the log version 2. The strict rules mean the version-1 reader stays as it is, and a version-2 reader is added beside it.
- If the event log ever outgrows JSON Lines, MCAP is the nearest fit, because it keeps payloads opaque the same way. That change would be a new record and a new log version.

## Sources

- JSON Lines, the format and its rules (UTF-8, one value per line, `\n` terminator): <https://jsonlines.org/>
- RFC 7464, JSON text sequences: §2.3 on skipping a malformed text, §2.4 on the newline as a truncation canary: <https://www.rfc-editor.org/rfc/rfc7464.html>
- RFC 8259, JSON: §6 on numbers that read back the same across tools: <https://www.rfc-editor.org/rfc/rfc8259#section-6>
- MCAP format specification (opaque messages on channels, major version in the magic, readers ignore unknown fields): <https://mcap.dev/spec>
- Minari, dataset standards (HDF5 and Arrow files, observation and action spaces in the metadata): <https://minari.farama.org/content/dataset_standards/>
- D4RL, dataset layout (`observations`, `actions`, `rewards`, `terminals`, `timeouts`): <https://github.com/Farama-Foundation/D4RL>
- MLflow, system tags (`mlflow.source.git.commit`): <https://mlflow.org/docs/latest/ml/tracking/tracking-api/>
- Weights & Biases, saving code and `diff.patch` of local changes: <https://docs.wandb.ai/guides/app/features/panels/code/>
- Blizzard s2client-proto, replays and game versions (input-only replays, the exact version needed to play one back): <https://github.com/Blizzard/s2client-proto/blob/master/docs/protocol.md>
- Blizzard s2protocol, a decoder module per base build: <https://github.com/Blizzard/s2protocol>
- skadistats compendium, the Dota 2 demo file (magic, then kind, tick, size and message bytes): <https://github.com/skadistats/compendium/blob/master/chapters/01-the-demo-file.md>
- Dota 2 demo message definitions, `CDemoFileHeader` with `network_protocol`: <https://github.com/mitsuhiko/dota2-demoinfo2/blob/master/demo.proto>
- Git LFS specification, the pointer file (`oid sha256:<hash>`, `size`): <https://github.com/git-lfs/git-lfs/blob/main/docs/spec.md>
- Git, `GIT_INDEX_FILE` and other environment variables: <https://git-scm.com/book/en/v2/Git-Internals-Environment-Variables>
- Python, `os.replace`: <https://docs.python.org/3/library/os.html#os.replace>
- Python, `str.splitlines` and the line boundaries it uses: <https://docs.python.org/3/library/stdtypes.html#str.splitlines>
