"""Integration tests: one scripted run on Maze, recorded end to end, then replayed and rebuilt.

They check the three things a run folder promises, as decision 0004 sets them:

- `run.json` reads back, and the log's `end` entry holds the scores and the outcome, which
  `read_scores` returns;
- `events.jsonl` replays: `replay_run` resets the same map, seed and settings on the server,
  sends the logged actions again, and every observation and result matches the log;
- the code the run came from rebuilds: a fresh clone at the recorded commit, with `code.diff`
  applied when the record names one, holds the same files, byte for byte, as the tree did when
  the run started.

The tree check reads every file git does not ignore, untracked ones included, which is what the
patch holds. A clean tree gives no `code.diff`, and the clone at the commit must then match alone.

Each run goes on until the game ends, so its `end` entry is `done` and holds an outcome. A cap
well past the measured end, tick 73,200 for the scripted agent, keeps a run that never ends from
running on.

Both the scripted run and a run that sends no actions must replay. The scripted run used not to
always replay: two runs of it could differ at tick 14,400, depending on what the server ran
before, until a reset turned off the place sound's wall-clock draw and emptied the entity pools.
The bridge doc's "A third finding" has the measurements.

They are marked `integration`, so a plain pytest run and the hooks leave them out. See conftest.py
for the command that runs them. To keep the run folders for reading, pass pytest a `--basetemp`.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path
from types import MappingProxyType
from typing import Any

import pytest

from bulwark_core.adapter import Outcome
from bulwark_core.code_state import CodeState, capture_code_state
from bulwark_core.events import read_events
from bulwark_core.lookup import find_adapter
from bulwark_core.loop import Agent, Episode, LoopSettings, Recording, run_episode
from bulwark_core.replay import Replay, replay_run
from bulwark_core.runs import DIFF_FILE, Distribution, read_run
from bulwark_core.scoring import read_scores
from bulwark_mindustry import server
from bulwark_mindustry.adapter import MindustryAdapter
from bulwark_mindustry.agents import IdleAgent, ScriptedAgent
from bulwark_mindustry.scoring import MindustryScorer

from .conftest import RunningServer

pytestmark = pytest.mark.integration

GAME = "mindustry"
MAP = "Maze"
SEED = 0
LOOP = LoopSettings(steps_per_decision=600, max_steps=120_000)
TARGET_WAVES = 5
"""The scripted agent's target on Maze, as its own integration test sets it."""


def git(cwd: Path, *args: str) -> bytes:
    """Run git in `cwd` with no variable from the caller that picks another repository."""
    executable = shutil.which("git")
    assert executable is not None, "git is not on PATH"
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    done = subprocess.run(  # noqa: S603
        [executable, *args], cwd=cwd, env=env, capture_output=True, check=False
    )
    assert done.returncode == 0, done.stderr.decode("utf-8", errors="replace")
    return done.stdout


def tree(top: Path) -> dict[str, bytes]:
    """Every file in the tree git does not ignore, tracked or not, with its bytes."""
    names = git(top, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
    files: dict[str, bytes] = {}
    for raw in names.split(b"\0"):
        if raw:
            name = os.fsdecode(raw)
            path = top / name
            # A tracked file deleted in the tree is still listed; the patch deletes it too.
            if path.is_file():
                files[name] = path.read_bytes()
    return files


def core() -> Distribution:
    return Distribution("bulwark-core", version("bulwark-core"))


@dataclass(frozen=True)
class Recorded:
    """A recorded run, and the state of the tree when it started."""

    episode: Episode
    folder: Path
    top: Path
    code: CodeState
    tree: dict[str, bytes]


def record(
    port: int,
    agent: Agent,
    runs_dir: Path,
    map_name: str = MAP,
    loop: LoopSettings = LOOP,
    settings: Mapping[str, Any] = MappingProxyType({}),
) -> Recorded:
    """Record one run of `map_name` at seed 0 with `agent`, from the checkout this file is in."""
    top = Path(git(Path(__file__).parent, "rev-parse", "--show-toplevel").decode().strip())
    code = capture_code_state(top)
    before = tree(top)
    recording = Recording(
        runs_dir=runs_dir,
        found=find_adapter(GAME),
        core=core(),
        commit=code.commit,
        diff=code.diff,
        agent={"name": type(agent).__name__},
    )
    with MindustryAdapter.connect(port) as mindustry:
        try:
            episode = run_episode(
                mindustry,
                agent,
                scorer=MindustryScorer(),
                map=map_name,
                seed=SEED,
                settings=settings,
                loop=loop,
                record=recording,
            )
        finally:
            mindustry.reset(server.DEFAULT_MAP, 0, {})
    assert episode.folder is not None
    return Recorded(episode, episode.folder, top, code, before)


def replay(port: int, folder: Path) -> Replay:
    """Replay a run folder on the server, then leave the server on its default map."""
    with MindustryAdapter.connect(port) as mindustry:
        try:
            return replay_run(mindustry, folder, found=find_adapter(GAME), core=core())
        finally:
            mindustry.reset(server.DEFAULT_MAP, 0, {})


@pytest.fixture(scope="module")
def scripted_run(
    mindustry_server: RunningServer, tmp_path_factory: pytest.TempPathFactory
) -> Recorded:
    """One recorded run of the scripted agent, shared by the tests that read it."""
    return record(mindustry_server.port, ScriptedAgent(), tmp_path_factory.mktemp("scripted"))


def test_a_scripted_run_leaves_its_record_its_scores_and_a_patch_that_rebuilds_its_code(
    scripted_run: Recorded, tmp_path: Path
) -> None:
    folder = scripted_run.folder
    found = find_adapter(GAME)

    # The folder: the record, the log, and the patch exactly when the tree had changes.
    names = {path.name for path in folder.iterdir()}
    assert names <= {"run.json", "events.jsonl", DIFF_FILE, "blobs"}
    assert {"run.json", "events.jsonl"} <= names
    assert (DIFF_FILE in names) == bool(scripted_run.code.diff)
    record = read_run(folder)  # checks the patch's SHA-256 against the record
    assert (record.game, record.pack) == (found.game, found.pack)
    assert (record.map, record.seed, record.code.commit) == (MAP, SEED, scripted_run.code.commit)
    assert record.settings["loop"] == LOOP.as_settings()

    # The end entry holds the scores and the outcome, and read_scores returns them.
    end = read_events(folder).entries[-1]
    assert (end.kind, end.reason) == ("end", "done")
    assert end.scores is not None
    assert end.outcome is not None
    result = read_scores(folder)
    assert (result.scores, result.outcome) == (end.scores, end.outcome)
    assert (result.scores, result.outcome) == (
        scripted_run.episode.scores,
        scripted_run.episode.outcome,
    )
    waves = {score.name: score.value for score in result.scores}["waves_run"]
    assert waves >= TARGET_WAVES

    # The code rebuilds: a fresh clone at the commit, plus the patch, is the tree byte for byte.
    clone = tmp_path / "clone"
    git(tmp_path, "clone", "--quiet", "--no-checkout", str(scripted_run.top), str(clone))
    git(clone, "checkout", "--quiet", "--detach", record.code.commit)
    if record.code.diff is not None:
        git(clone, "apply", "--binary", str(folder / record.code.diff.path))
    rebuilt = tree(clone)
    assert rebuilt.keys() == scripted_run.tree.keys()
    assert sorted(name for name in rebuilt if rebuilt[name] != scripted_run.tree[name]) == []


def test_a_run_that_sends_no_actions_replays_every_entry(
    mindustry_server: RunningServer, tmp_path: Path
) -> None:
    idle = record(mindustry_server.port, IdleAgent(), tmp_path)
    end = read_events(idle.folder).entries[-1]
    assert (end.reason, end.outcome) == ("done", Outcome.LOSS)
    replayed = replay(mindustry_server.port, idle.folder)
    assert replayed.mismatch is None
    assert replayed.checked == len(read_events(idle.folder).entries)


def test_a_run_that_asks_for_the_ground_logs_it_once_and_replays_every_entry(
    mindustry_server: RunningServer, tmp_path: Path
) -> None:
    loop = LoopSettings(steps_per_decision=600, max_steps=1_200)
    run = record(mindustry_server.port, IdleAgent(), tmp_path, loop=loop, settings={"ground": True})
    assert read_run(run.folder).settings["adapter"] == {"mode": "survival", "ground": True}
    # The log holds each observation as a string of JSON, so the quotes in it are escaped.
    assert (run.folder / "events.jsonl").read_text(encoding="utf-8").count(r"\"ground\"") == 1
    assert replay(mindustry_server.port, run.folder).mismatch is None


def test_a_scripted_run_replays_every_entry(
    mindustry_server: RunningServer, scripted_run: Recorded
) -> None:
    assert replay(mindustry_server.port, scripted_run.folder).mismatch is None
