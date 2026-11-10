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

- Create the GitHub repository and make it public. Waits on the maintainer's go-ahead. First run the full-history secret scan and review every doc and commit for private content.
- Add the GitHub Actions check. Waits on the remote. Use one job that runs the local hooks, with actions pinned to commit hashes.
- Add Dependabot. Waits on the remote. Cover GitHub Actions and the pre-commit hooks with a 7-day cooldown, then Gradle and uv when their files exist.
- Protect the main branch. Waits on the remote. Require a pull request, passing checks and a path guard for the CODEOWNERS paths, enforced for admins too. Block force-push and direct push. Set the default Actions token to read-only, allow only the actions in use, and give fork pull requests no secrets. Turn on secret scanning with push protection.
- Set up the pre-merge reviewer. Waits on the remote. Add its configuration for this repo, which is kept outside this repo, then confirm the first pull request shows under the routine's Webhook filter.

## In progress

<!-- Open work and next steps, most important first. -->

- Prove the Mindustry bridge: one wave's full state out, one turret placed and built, and a ticks-per-second measurement. Start with a minimal plugin that answers one observe request.
- Write the core adapter interface in code. Start from the sketch in the architecture doc, revised with what the bridge proof finds.
- Pin Gradle with the Gradle wrapper. Add it with the plugin's first build file, which also pins the Mindustry dependency.
- Add a Python project file with the Python code. Make uv refuse releases under 7 days old and source builds, commit the lock file, and add ruff, mypy, pytest and pip-audit as hooks.
- Add a test hook to the local checks, in the same change as the first tests.
- Remove the "no code yet" wording from the docs. Do it in the first change that adds code.

## Done

<!-- Recent finished entries, newest first. Older ones go to archive/done-YYYY-MM.md. -->

- Scaffold the repo: docs, per-folder licensing under REUSE, design plans, local checks and toolchain pins.
