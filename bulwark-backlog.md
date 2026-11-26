---
type: record
status: active
created: 2026-11-26
---

# bulwark backlog

Open work for bulwark. Closed work is in [bulwark-archive.md](bulwark-archive.md). Facts git can't show are in [bulwark-notes.md](bulwark-notes.md).

## Links

- Repo: https://github.com/kphutt/bulwark
- Board: this file
- Ask for work: [open an issue](https://github.com/kphutt/bulwark/issues/new/choose)

## How this file works

<!-- backlog-rules v1. Copied from the fleet template; change it there, not here. -->

- **One writer.** Only the backlog step changes this file, the archive and the notes. It runs from `main` after merges, as its own small PR. Feature PRs, contributor PRs included, never edit these three files.
- **Closing.** A PR names the item it finishes with a `Closes: BW-12` line in its body, which becomes the squash commit body. After merge, the backlog step moves the row to the archive with the PR and the commit.
- **IDs.** Every item has a permanent ID that never changes and is never reused. The `BW-` prefix keeps GitHub from reading it as an issue or PR number. Only the backlog step assigns IDs. It takes the `Next ID` below and raises it in the same commit.
- **Order.** A row's position is its order, and the top row goes first. The next item is the top row of In progress, or else the top row of Ready.
- **Sections are status.** In progress: an open PR declares it. Blocked: waiting on something, named in Next step. Ready: defined, with a Done when. Needs definition: not yet ready to build.
- **Who.** `agent`: any agent may pick it up. `maintainer`: it needs the maintainer, for example a secret, an account setting or a call on taste.
- **Effort.** S: under an hour. M: a few hours. L: a day or more. ?: not sized yet.
- **Public.** This file is public. It never holds an unfixed security issue, a private link, personal data or a local path. People appear only by @handle.
- **Asking for work.** Open a GitHub issue. Accepted issues become rows that cite the issue number.

Next ID: BW-14

## In progress

| # | Item | Who | Effort | Description | Next step | Done when |
|---|---|---|---|---|---|---|
| BW-1 | Add the verify workflow and Dependabot | agent | S | One job that runs the local hooks, with actions pinned to commit hashes, and Dependabot for GitHub Actions and the pre-commit hooks with a 7-day cooldown. Open as PR #1. | Merge PR #1 | The verify check passes on `main` and Dependabot is enabled |
| BW-3 | Set up the pre-merge reviewer | maintainer | S | Add the reviewer's configuration for this repo, which is kept outside this repo. It is being armed now. | Confirm the first pull request shows under the routine's Webhook filter | The first pull request shows under the routine's Webhook filter |

## Blocked

| # | Item | Who | Effort | Description | Next step | Done when |
|---|---|---|---|---|---|---|
| BW-4 | Make the repository public | maintainer | S | Before that, run the full-history secret scan again and review every doc and commit for private content. | Waiting on: the maintainer's go-ahead | The maintainer has approved, the scan is clean and the repo is public |
| BW-12 | Turn on secret scanning and push protection | maintainer | S | GitHub does not offer them on a private repo. They turn on with the public flip. | Waiting on: BW-4, making the repository public | Secret scanning and push protection are on |

## Ready to build

| # | Item | Who | Effort | Description | Next step | Done when |
|---|---|---|---|---|---|---|
| BW-2 | Add a required path guard for the CODEOWNERS paths | agent | M | A required check that flags a pull request touching a path in CODEOWNERS, so a person reviews it before merge. Branch protection is already on (see BW-13). Code-owner review stays off, because a sole owner cannot approve their own pull request. | Write the check as a job in the verify workflow, then add it to the required checks | The check is required on `main` and flags a test pull request that touches a CODEOWNERS path |
| BW-5 | Prove the Mindustry bridge | agent | L | One wave's full state out, one turret placed and built, and a ticks-per-second measurement. | Start with a minimal plugin that answers one observe request | The three results are written up, with the measured ticks per second |
| BW-6 | Write the core adapter interface in code | agent | M | Start from the sketch in the architecture doc, revised with what the bridge proof finds. | Wait for the BW-5 findings, then revise the sketch | The interface is in `core/` with tests, and the architecture doc matches it |
| BW-7 | Pin Gradle with the Gradle wrapper | agent | S | Add it with the plugin's first build file, which also pins the Mindustry dependency. Add a Gradle entry to Dependabot with a 7-day cooldown. | Do it in the change that adds the plugin's first build file | The wrapper and the Mindustry dependency are pinned, and Dependabot covers Gradle |
| BW-8 | Add a Python project file | agent | S | Add it with the Python code. Make uv refuse releases under 7 days old and source builds, commit the lock file, and add ruff, mypy, pytest and pip-audit as hooks. Add a uv entry to Dependabot with a 7-day cooldown. | Do it in the change that adds the first Python code | The project file and lock file are committed, the four hooks run, and Dependabot covers uv |
| BW-9 | Add a test hook to the local checks | agent | S | Add it to `.pre-commit-config.yaml` in the same change as the first tests. | Do it in the change that adds the first tests | `pre-commit run --all-files` runs the tests |
| BW-10 | Remove the "no code yet" wording from the docs | agent | S | Do it in the first change that adds code. | Do it in the first change that adds code | No doc says there is no code yet |

## Needs definition

| # | Item | Who | Effort | Description | Next step | Done when |
|---|---|---|---|---|---|---|
| | Nothing needs definition | | | | | |
