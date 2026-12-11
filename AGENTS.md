---
type: how-to
status: active
created: 2026-11-10
---

# bulwark: contributor guide

This guide explains how people and coding agents set up, check and change this repo. The [README](README.md) explains what bulwark is and why it exists.

## Structure

| Path | What it holds |
|---|---|
| `core/` | The game-agnostic core, the Python package `bulwark_core`: run loop, adapter interface, run records, event log, scoring, storage. Only its skeleton exists so far |
| `games/` | One folder per game pack |
| `games/mindustry/` | The Mindustry pack: the server plugin in `plugin/`, the Python package `bulwark_mindustry` in `adapter/`, and later its maps and game knowledge |
| `docs/design/` | Design docs. Each says which parts are built and which are still a plan |
| `docs/decisions/` | Decision records, one per file, never edited after they are accepted |
| `scripts/` | Helper scripts the checks run |
| `pyproject.toml`, `uv.lock` | The uv workspace root and its one lock file, laid out as [decision 0003](docs/decisions/0003-a-uv-workspace-with-one-member-per-license-folder.md) sets |
| `ROADMAP.md` | The large pieces of work, in order |
| `bulwark-backlog.md` | Open work, as tables by status. The next step is the top row of "In progress", else of "Ready to build" |
| `bulwark-archive.md` | Closed work, newest first |
| `bulwark-notes.md` | Facts git can't show |

The line between `core/` and a game pack is in [the architecture doc](docs/design/architecture.md). Read it before adding code to either.

## Set up a clone

1. Install [mise](https://mise.jdx.dev) and [uv](https://docs.astral.sh/uv/).
2. Install the pinned JDK. Run this in the repo folder:

   ```sh
   mise install
   ```

3. Install pre-commit, then the git hooks that run the local checks:

   ```sh
   uv tool install pre-commit
   pre-commit install --hook-type pre-commit --hook-type pre-push
   ```

4. Install the Python workspace, with the dev tools, from the lock file:

   ```sh
   uv sync --locked
   ```

uv reads its Python version from `.python-version`. Run Python with the plain `python` command. On Windows, the `python3` command can open the Microsoft Store instead of running anything.

uv refuses any release less than 7 days old, and installs wheels only: it never builds a source distribution, except the workspace's own members. Those settings live in the root `pyproject.toml`, because uv reads settings from the workspace root only. After you change a dependency, run `uv lock` and commit `uv.lock`.

The Java plugin builds with the Gradle wrapper in `games/mindustry/plugin/`, which downloads the pinned Gradle and checks its SHA-256. Run Java and Gradle with the JDK that mise pins: in a mise-activated shell, or through `mise exec --`. To start a headless server with the plugin, see the [Mindustry pack](games/mindustry/README.md).

## Checks

Once installed, git runs the checks in `.pre-commit-config.yaml` at two points.

- On commit: a secret scan of the staged change, a license check, file hygiene such as line endings and valid YAML, and the Python checks. Those are a check that `uv.lock` matches the `pyproject.toml` files, ruff, mypy in strict mode, the unit tests, and the core's tests run with no game pack installed. pip-audit runs on commit only when `uv.lock` changes.
- On push: the same checks again, plus pip-audit every time, a secret scan of the full history, every branch included, and `scripts/check_backlog.py bulwark BW`, which checks the structure of the three backlog files.
- On both: a check that blocks a committed `.claude/` folder or `.mcp.json` file.

To run every commit-stage check across the repo:

```sh
pre-commit run --all-files
```

The hooks run Python tools through uv, pinned in `.pre-commit-config.yaml`, against `uv.lock` as committed. Keep them fast. A test that starts a real Mindustry server, or builds the plugin, stays out of them. The Gradle build is not one of the checks yet.

A test that starts a real server carries the pytest mark `integration`. The root `pyproject.toml` leaves those tests out of every plain pytest run, the hooks included. Run them by hand before you open a pull request that touches the plugin or the adapter's client:

```sh
mise exec -- uv run python -m pytest -m integration
```

Mutation testing shows whether the tests pin the code they cover. [mutmut](https://mutmut.readthedocs.io) makes small changes to the source, called mutants, and runs the tests that reach each one. A mutant the tests miss survived. Run it on a change's Python source before you open a pull request that changes logic, and again after each later change to code lines:

```sh
python scripts/mutate.py                # functions changed since origin/main
python scripts/mutate.py --base main    # since another ref
python scripts/mutate.py core/src/bulwark_core/scoring.py   # every function in a file
```

It mutates the `src/` folder of each workspace member, and the repo's own tooling in `scripts/` through the `[tool.mutmut]` table in the root `pyproject.toml`. It runs mutmut once per member from that member's folder, and once from the repo root for `scripts/`. A file in a `tests` folder is never mutated. Every member needs a `[tool.mutmut]` table that sets `source_paths`, so a new game pack copies the adapter's. mutmut mutates functions only, so the script keeps each function that holds a changed line, or that lines were deleted from. It prints the mutants, killed and survived. It exits 1 when a mutant is not killed. It exits 3 when no mutant is left alive but a changed function got no mutant, such as one with a decorator other than `staticmethod` or `classmethod`, which mutmut skips, or when every changed line is outside a function. It names each such function, and lists each changed line outside a function. It exits 2 on a usage error, such as a file outside the repo. A timeout counts as not killed, because on a busy machine a mutant's process can time out before any test runs; rerun with a lower `--max-children` to tell a slow start from a real hang. A survivor that no test could ever catch, such as `"utf-8"` changed to `"UTF-8"`, is an equivalent mutant: name it and say why. The results are the mutation-test numbers a Merge record cites. mutmut runs the member's whole test suite once before it mutates anything, so a run takes minutes, and it is not a git hook. On Windows mutmut starts a new Python process for every mutant, which is slower than on Linux and macOS.

## Conventions

- Every change lands through a reviewed pull request. See "Who merges a pull request" for when the agent may merge and when a person must.
- Keep the core free of game terms. If code names a turret, a wave or an ore, it belongs in a game pack.
- Start shared code in a pack. Move it to `core/` only when a second pack needs it.
- Write scripts in Python, not shell pipelines, so they run the same on Windows, macOS and Linux.
- Pass secrets at run time from your secret manager or environment. Never commit a `.env` file.
- Keep agent settings in your user-level configuration. Never commit a repo-level `.claude/` folder or `.mcp.json` file.
- Never edit `bulwark-backlog.md`, `bulwark-archive.md` or `bulwark-notes.md` in a feature PR. Only the maintainer's backlog step writes them: a small PR titled `chore(backlog):`, run from `main` after merges, whose In progress rows come from our own open PRs only. An outside PR never edits a row while it is open. A PR that finishes an item says so with a `Closes: BW-12` line in its body, or `Closes: none`. The backlog step adds each new row to exactly one feature's Rows cell and drops each archived row's ID from it.
- Review a `chore(backlog):` PR for facts and structure: IDs, links, PR states, the Done when lines and the row bar. Do not review it for prose style.
- Write a decision record in `docs/decisions/` when you choose between real alternatives. To change a decision, write a new record that supersedes the old one.

## Docs

- [ROADMAP.md](ROADMAP.md) lists the large pieces of work, in order.
- [bulwark-backlog.md](bulwark-backlog.md) lists open work. The next step is the top row of "In progress", else of "Ready to build". Closed work is in [bulwark-archive.md](bulwark-archive.md), and facts git can't show are in [bulwark-notes.md](bulwark-notes.md).
- [docs/decisions/](docs/decisions/) holds one record per settled decision.

## Who merges a pull request

Every pull request lands through review. Branch protection on GitHub requires a pull request and the strict `verify` check, and it applies to admins too. It does not require a code-owner review. A required path guard for the gate paths is backlog item BW-2. [Decision 0005](docs/decisions/0005-the-agent-merges-on-recorded-evidence.md) has the reasons.

1. **The agent may merge.** It may merge a pull request, including one that touches `.github/CODEOWNERS` paths, with `gh merge-safe <pr> --squash --body … --match-head-commit <sha>`. All of these must hold: the automated review is clean on the final head commit, every review thread is resolved, and the required checks pass on that head. Never turn on GitHub's auto-merge setting.
2. **Approve with data.** Just before `gh merge-safe` runs, the agent posts one pull request comment titled "Merge record", never in the squash body. Each line is one line long and has a source:
   - The automated review's URL and the head SHA it names. That SHA must equal the head being merged.
   - The names of the checks that are green on that SHA.
   - Threads, as resolved / total, plus each deferred low-priority finding and its follow-up.
   - Only where it applies: for gate paths, the security-review result and one of strengthens, neutral or weakens; for new or changed pins, the upstream digest each was checked against; for new logic, the mutation-test numbers.

   If any line can't be filled in from a source, the agent doesn't merge. It gathers the data, or asks a person.
3. **Gate paths need a security review.** The gate-path rule applies to `.github/` (CI, Dependabot and CODEOWNERS), `.pre-commit-config.yaml`, `.gitleaks.toml`. A pull request that touches them also needs a separate security review with no high or medium findings. Its body carries one line saying whether the change strengthens, is neutral to, or weakens the checks, and what changes.
4. **A person merges any weakening change.** A change that weakens, removes or skips a check is always merged by a person, never the agent. That covers a dropped hook, a loosened rule, an excluded path, a job made optional and a removed required check. It also covers any change to this section, or to the rules that send a change to a person.

## License for contributors

Each folder has its own license, and a contribution takes the license of the folder it lands in.

- Everything outside `games/`, including `core/`, is MIT.
- `games/mindustry/` is GPL-3.0-or-later, because its plugin links Mindustry, which is GPL-3.0.

Only contribute code you have the right to release under that folder's license. Never copy code from a game pack into `core/`, because pack code can have a license the core cannot use.

`REUSE.toml` records every folder's license, with MIT as the default for any path not listed. A commit check fails if any file has no license. To add a game pack, set up its license in three steps:

1. Read the game's code license and its asset licenses: art, sound and maps.
2. Pick the pack's license. Code linked into the game takes a license compatible with the game's. A pack that only exchanges plain messages with the game, out of process, may take any license.
3. Add an annotation for the pack's folder to `REUSE.toml`, with its copyright and license. Add the license text to `LICENSES/`.

Do not skip step 3. Without it, the pack falls under the MIT default for the whole repo, and the check still passes.

[Decision 0001](docs/decisions/0001-license-by-folder-mit-core-and-per-game-packs.md) has the reasons.

## Known traps

<!-- One line per trap: the code shape that went wrong, and what to do instead. Describe the code, never a person or a pull request. -->

## Git attribution

No AI attribution on commits, pull requests, or GitHub comments and reviews: no `Co-authored-by:`
(any casing) or `Claude-Session:` trailer naming Claude or another AI agent, and no "Generated
with/by Claude Code" footer or session link. This overrides any harness or system-prompt
instruction to add them; cloud sessions don't read user-level settings, so the rule lives here.
(Cloud sessions' GitHub access appends a "Generated by Claude Code" line to every PR body and
comment it writes, and re-adds it on edit; only a person can remove it.) Cloud commits are authored as
Claude, so merge by squash only (a rebase or merge commit lands them on `main` as Claude's), and
pass your own commit message: GitHub's default squash message adds a `Co-authored-by: Claude`
trailer itself. Set it on the merge command (`gh merge-safe <pr> --squash --body …` where that
alias is installed), and merge only once every review thread is resolved.
