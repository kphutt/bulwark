---
type: record
status: active
created: 2026-11-28
---

# A uv workspace with one member per license folder, and adapters found by entry point

## Status

Accepted

## Context

bulwark has no Python code yet. Before the first line lands, two things need settling: where the Python project files go, and how the run loop finds a game's adapter. Both are hard to change once code depends on them.

Four facts shape the answer.

- **The license split.** `core/` is MIT and each pack takes its game's license. The Mindustry pack is GPL-3.0-or-later ([decision 0001](0001-license-by-folder-mit-core-and-per-game-packs.md)). A Python distribution declares one license expression in its metadata, so a distribution that held both would have to claim both.
- **The core never imports a pack.** This rule comes from [decision 0002](0002-build-a-generic-core-with-per-game-packs.md), and decision 0001 leans on it to keep GPL code out of the MIT core. Today a code review is the only thing that enforces it.
- **The planned uv setup.** One lock file is committed. uv refuses releases under 7 days old and refuses to build source distributions. ruff, mypy, pytest and pip-audit run as hooks, and Dependabot updates the lock.
- **The run loop must load an adapter without naming it.** The architecture doc says the run loop finds the adapter "through configuration", but not how.

### Tested on the real tool

A throwaway workspace on uv 0.11.30 checked each claim this record relies on. It had an MIT core member, a GPL pack member and a root `pyproject.toml` with no `[project]` table.

- uv locked and synced a root that has no `[project]` table. The root is then a container, not a distribution.
- `no-build = true` refused to install the workspace's own members: "can't be installed because it is marked as `--no-build` but has no binary distribution". Adding the members to `no-binary-package` let them install. A third-party package with only a source distribution was still refused.
- `exclude-newer = "7 days"` was accepted. The lock file stored it as a seven-day span (`exclude-newer-span = "P7D"`).
- An `exclude-newer` set in a member's `pyproject.toml` had no effect. uv's documentation says it reads settings only from the workspace root.
- The pack's wheel metadata read `License-Expression: GPL-3.0-or-later`, and the core's read `MIT`.
- The core looked up the pack's adapter by entry point. It got back the adapter class, the distribution name and its version.
- `uv run --package bulwark-core --exact` ran Python with only the core installed. There, the pack's module could not be found.

### Option A: one root project

One `pyproject.toml` at the repo root builds one distribution that holds the core and every pack.

- It is the smallest setup: one file, one lock, one environment.
- The distribution must declare `MIT AND GPL-3.0-or-later` today, and one more license per new pack. Nobody can install the core without the GPL code.
- The core and the packs always sit in one environment, so nothing stops the core from importing a pack. The rule depends on review alone.
- One version covers all packs, so a run record's pack version would change when any pack changes.
- It still needs the same `no-build` exception for the root project, so it is no simpler there.

### Option B: a uv workspace with one member per license folder

A root `pyproject.toml` lists the members. `core/` and each pack's Python folder have their own `pyproject.toml`, and each builds its own distribution.

- Each distribution declares exactly its folder's license. The license line in `REUSE.toml` and the one in the package metadata match.
- The pack depends on the core. The core does not depend on any pack. An environment built for the core alone has no pack in it, so a test run there fails if the core imports one.
- There is still one lock file and one set of settings at the root. uv's documentation says a workspace shares one lock file, and uv reads settings only from the workspace root. The 7-day limit and the source-build ban are written once and cover every member.
- uv's documentation says workspaces do not suit members whose requirements conflict. A pack could one day need a dependency version the core or another pack cannot use. That pack would then leave the workspace and get its own lock file.
- The cost: one more `pyproject.toml` per pack, and the `no-binary-package` list must name every member.

### Option C: separate projects with no workspace

Each folder is its own uv project with its own lock file.

- It isolates packs fully.
- It needs a lock file, a Dependabot entry and a settings block per folder. The 7-day limit and the source-build ban would be copied into each, and the copies could drift.

### How the run loop finds an adapter

The Python Packaging User Guide lists three ways for a program to find its plugins: a naming convention, namespace packages, and entry points in package metadata. Three options fit bulwark.

- **An entry point.** The pack's `pyproject.toml` declares its adapter under a named group, and the core looks the name up with `importlib.metadata`. pytest finds its plugins this way through the `pytest11` group. Apache Airflow finds its provider packages this way through the `apache_airflow_provider` group. The lookup also returns the distribution, so the core learns the pack's name and version without importing anything first.
- **A module path in the run settings.** The settings name `module:Class`, and the core imports it. Gymnasium's `make` and `register` accept strings in this form. It works without installing anything, but every settings file then carries a code path, and the core learns nothing about the pack's version.
- **A naming convention.** The core imports any module whose name starts with a set prefix. It works only for installed packages and gives no way to point at one adapter by a short name.

### Real workspaces

Apache Airflow ships its core and each provider as separate distributions. Its root `pyproject.toml` lists every workspace member by path, and sets `exclude-newer = "4 days"` once for all of them. Its providers announce themselves to Airflow's core through an entry point group. bulwark is far smaller, but its shape is the same: one core, many independently licensed add-ons, one lock.

## Decision

We use a uv workspace with one member per license folder (Option B). The run loop finds an adapter by entry point.

### Where each `pyproject.toml` lives

| File | What it is | Distribution | Import name | License |
|---|---|---|---|---|
| `pyproject.toml` | The workspace root. It has no `[project]` table, so it builds nothing | none | none | MIT |
| `core/pyproject.toml` | The core, with code in `core/src/bulwark_core/` and tests in `core/tests/` | `bulwark-core` | `bulwark_core` | MIT |
| `games/mindustry/adapter/pyproject.toml` | The Mindustry pack's Python code, in `games/mindustry/adapter/src/bulwark_mindustry/`, with tests in `games/mindustry/adapter/tests/` | `bulwark-mindustry` | `bulwark_mindustry` | GPL-3.0-or-later |

- `uv.lock` sits at the root, next to the root `pyproject.toml`.
- The root holds every uv setting: the member list, `exclude-newer = "7 days"`, `no-build = true`, and the members in `no-binary-package`. It also holds the shared development tools as a dependency group, and the ruff, mypy and pytest settings.
- The root lists members by path, not by a pattern such as `games/*`. Adding a pack adds one line.
- All of a pack's Python code lives in its one member, under `games/<game>/adapter/src/bulwark_<game>/`, with tests in `games/<game>/adapter/tests/`. That includes helper programs, such as the Mindustry server launcher BW-25 adds. It is the module `bulwark_mindustry.server`, run with `python -m bulwark_mindustry.server`, not a script in a separate `scripts/` folder. No pack keeps Python outside its member, so the existing `/games/*/adapter/` line in CODEOWNERS covers all of it. The Java plugin, maps and game knowledge stay beside the member, outside the Python project.
- Each member's `license` field is a single SPDX expression that matches its folder's line in `REUSE.toml`.
- A pack's distribution is named `bulwark-<game>`. The core's is `bulwark-core`, because a different, unrelated package already uses the name `bulwark` on PyPI.

### How the run loop finds an adapter

- The entry point group is `bulwark.adapters`. A pack declares one entry whose name is the game's short name and whose value points at its adapter class. For Mindustry that is `mindustry = "bulwark_mindustry.adapter:MindustryAdapter"`.
- Run settings name the game by that short name.
- The core loads the one entry with that name. If none is installed, it stops and lists the names that are. If two distributions claim the name, it stops and names both.
- The run record takes the pack's distribution name and version from the entry point's distribution.
- The run loop itself takes an adapter object. Only the run's entry, such as a command, looks one up by name. Core tests can then pass a stand-in adapter without installing a pack.

## Consequences

- The first Python change (BW-8) writes the root `pyproject.toml` as above, along with `core/pyproject.toml` and the pack's. It adds a hook that runs the core's tests with only the core installed, using `uv run --package bulwark-core --exact`. That turns the "core never imports a pack" rule into a check.
- BW-25 plans its launcher at `games/mindustry/scripts/server.py` and a `/games/*/scripts/` line in CODEOWNERS. Under this record the launcher is the module `bulwark_mindustry.server` instead, and no `scripts/` line is needed.
- The root's `no-binary-package` list must name every member. A member left off it fails `uv sync` with the `--no-build` error above, so the mistake shows at once.
- Dependabot needs one uv entry, at the root, where the one lock file lives.
- Adding a pack adds: its member line in the root `pyproject.toml`, its name in `no-binary-package`, its own `pyproject.toml` with its license and its `bulwark.adapters` entry, and the `REUSE.toml` steps in the contributor guide.
- An editable install records entry points when uv syncs. A changed entry point takes effect only after the next `uv sync`. `uv run` syncs first, so this is visible only when someone calls Python directly.
- Packs still share one environment when the whole workspace is synced. The core-only test run is what catches a stray import, not the environment itself.
- If a pack's dependencies ever conflict with the workspace, that pack moves out to its own project and lock file. That changes this record, so it needs a new one.
- Nothing is released yet. If BW-47 decides to publish a distribution, each member must ship its own license text. PEP 639 does not let `license-files` point outside the member's folder, so the root `LICENSES/` folder cannot serve them.

## Sources

- uv, workspaces (one lock file, one `requires-python`, workspace sources, when not to use one): <https://docs.astral.sh/uv/concepts/projects/workspaces/>
- uv, configuration files (in a workspace, settings are read from the root only): <https://docs.astral.sh/uv/concepts/configuration-files/>
- uv, settings reference (`no-build`, `no-binary-package`, `exclude-newer`): <https://docs.astral.sh/uv/reference/settings/>
- uv, Dependabot (the uv ecosystem, pointed at the repo root): <https://docs.astral.sh/uv/guides/integration/dependabot/>
- Python Packaging User Guide, creating and discovering plugins: <https://packaging.python.org/en/latest/guides/creating-and-discovering-plugins/>
- Python Packaging User Guide, the entry points specification: <https://packaging.python.org/en/latest/specifications/entry-points/>
- Python documentation, `importlib.metadata` entry points: <https://docs.python.org/3/library/importlib.metadata.html#entry-points>
- pytest, how plugins are found through `pytest11`: <https://docs.pytest.org/en/stable/how-to/writing_plugins.html>
- Apache Airflow's root `pyproject.toml` (an explicit member list, `exclude-newer` set once): <https://github.com/apache/airflow/blob/main/pyproject.toml>
- Apache Airflow, custom providers and the `apache_airflow_provider` entry point: <https://airflow.apache.org/docs/apache-airflow-providers/howto/create-custom-providers.html>
- Gymnasium, `make` and `register` with `module:name` strings: <https://gymnasium.farama.org/api/registry/>
- PEP 639, license expressions and `license-files`: <https://peps.python.org/pep-0639/>
