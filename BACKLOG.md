---
type: reference
status: active
created: 2026-11-10
---

# Backlog

<!-- One line per entry: a title that says the task, then the next step. Written for a public
reader: no local paths, no personal data, no private tracker links, no unfixed security findings.
Move an entry to Done when it ships. When Done grows long, move its older entries to
archive/done-YYYY-MM.md (one file per month). -->

## Blocked

<!-- Waiting on something outside the repo. Name what it waits on. -->

- Create the GitHub repository and make it public. Waits on the maintainer's go-ahead. Before it: run the full-history secret scan and review every doc and commit for anything private.

## In progress

<!-- Open work and next steps, most important first. -->

- Prove the Mindustry bridge end to end: one wave's full state out, one turret placed and built, and a ticks-per-second measurement. The next step is a minimal plugin that answers one observe request.
- Write the core adapter interface in code. Start by revising the sketch in the architecture doc with what the bridge proof finds.
- Pin Gradle with the Gradle wrapper. Add it with the plugin's first build file, which also pins the Mindustry dependency.
- Add a test hook to the local checks, in the same change as the first tests.
- Add the GitHub Actions check once the remote exists. Use one job that runs the same hooks as the local checks, with actions pinned to commit hashes.
- Add Dependabot once the remote exists. Cover GitHub Actions and the pre-commit hooks, each with a 7-day cooldown. Add Gradle and uv when their files are added.
- Protect the main branch once the remote exists. Require a pull request and passing checks, and turn on secret scanning with push protection. Add a required path guard for the paths in CODEOWNERS.
- Set up the pre-merge reviewer once the remote exists. Its configuration for this repo is kept outside this repo.

## Done

<!-- Recent finished entries, newest first. Older ones go to archive/done-YYYY-MM.md. -->

- Scaffold the repo: docs, per-folder licensing under REUSE, design plans, local checks and toolchain pins.
