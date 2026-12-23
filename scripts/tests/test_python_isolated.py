"""Every `python` command that a hook or a workflow step names must have -I right after `python`.

Without it, Python looks for modules in the current folder, or in the folder of the script it runs,
before its own. A file there could then run in place of a tool or a standard module. -I takes that
folder off the import path.

This reads the workflows' `run` steps, the hooks' commands and the commands in
scripts/python_checks.py, and the two commands scripts/mutation/mutate.py builds. It matches by
spelling: `python` and `uv run` with a module or a script. A Python started in another way is not
seen, and neither is what those commands start in turn.
"""

from __future__ import annotations

import ast
import importlib.util
import re
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
WORKFLOWS = sorted((REPO / ".github" / "workflows").glob("*.y*ml"))
# Python's name, with or without a folder, then an argument. `--python <path>` is an option.
OPEN = re.compile(r"(?<![\w-])python[\d.]*(?:\.exe)?[\"']?[ \t]+(?!-I\s)\S.*")
# uv starts Python itself, without -I, for a module or a script. The options come first, and those
# named here take a value.
UV_RUN = re.compile(
    r"\buv[ \t]+(?:-\S+[ \t]+(?:[^-\s]\S*[ \t]+)?)*run[ \t]+"
    r"(?:(?:-w|--(?:directory|extra|group|package|project|python|with))[ \t]+\S+[ \t]+|-\S+[ \t]+)*"
    r"(?:-m|--module|-s|--script|[^-\s]\S*\.py)(?=\s|$).*"
)


def not_isolated(command: str) -> list[str]:
    """Return each place where a shell command starts Python without -I as its first option."""
    joined = re.sub(r"\\\r?\n", " ", command)
    return OPEN.findall(joined) + UV_RUN.findall(joined)


def run_steps(workflow: dict[str, Any]) -> list[str]:
    return [
        str(step["run"])
        for job in workflow["jobs"].values()
        for step in job.get("steps", [])
        if "run" in step
    ]


def hook_commands(config: dict[str, Any]) -> list[str]:
    return [
        " ".join([hook.get("entry", ""), *map(str, hook.get("args", []))])
        for repo in config["repos"]
        for hook in repo["hooks"]
    ]


def listed_commands(source: str) -> list[str]:
    """Return each list in a script that names Python or starts with `*uv()`, as one line."""
    lists = [
        [item.value if isinstance(item, ast.Constant) else ast.unparse(item) for item in node.elts]
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.List)
    ]
    commands = [words for words in lists if "python" in words or words[:1] == ["*uv()"]]
    return [" ".join(map(str, words)).replace("*uv()", "uv", 1) for words in commands]


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda path: path.name)
def test_every_python_command_in_a_workflow_is_isolated(path: Path) -> None:
    commands = run_steps(yaml.safe_load(path.read_text(encoding="utf-8")))
    assert commands
    assert [bad for command in commands for bad in not_isolated(command)] == []


def test_every_python_command_in_a_hook_is_isolated() -> None:
    config = yaml.safe_load((REPO / ".pre-commit-config.yaml").read_text(encoding="utf-8"))
    commands = hook_commands(config)
    assert any("python -" in command for command in commands)
    assert [bad for command in commands for bad in not_isolated(command)] == []


def test_every_python_command_in_python_checks_is_isolated() -> None:
    commands = listed_commands((REPO / "scripts" / "python_checks.py").read_text(encoding="utf-8"))
    assert len(commands) == 3
    assert [bad for command in commands for bad in not_isolated(command)] == []


@pytest.mark.parametrize(
    "command",
    [
        "python -m pytest",
        "python3 -m pytest",
        "python3.13 -m pytest",
        "uv run --frozen python -m ruff check",
        ".venv/bin/python -m pytest",
        ".venv/Scripts/python.exe -m pytest",
        '"${VENV}/bin/python" -m pytest',
        "python scripts/check_backlog.py",
        "python -q -I -m pytest",
        "python \\\n  -m pytest",
        "echo a\npython -m pytest",
        "uv run -m pytest",
        "uv --directory a run -m pytest",
        "uv run --with a -m pytest",
        "uv run -w a -m pytest",
        "uv --quiet run --frozen --group dev --module pytest",
        "uv run --frozen scripts/check_backlog.py bulwark BW",
        "uv run \\\n  --script a.py",
    ],
)
def test_a_python_without_the_flag_is_found(command: str) -> None:
    assert len(not_isolated(command)) == 1
    assert len(not_isolated(f"python -I a.py && {command}")) == 1


@pytest.mark.parametrize(
    "command",
    [
        "python -I -m pytest",
        'python3 -I "${RUNNER_TEMP}/a.py"',
        "python \\\n  -I -m pytest",
        "python -I a.py --python .venv/bin/python",
        "uv venv --python 3.13",
        "uv run --frozen python -I -m ruff check a.py",
        "uv run --frozen ruff check a.py",
        "uv --directory a run ruff check a.py",
        "uv run --with a ruff check a.py",
        "uv run --group dev pytest -m integration a.py",
        "ruff check",
    ],
)
def test_an_isolated_python_or_none_is_accepted(command: str) -> None:
    assert not_isolated(command) == []


def test_the_readers_see_args_and_lists() -> None:
    hooks = [{"id": "a", "entry": "python", "args": ["-m", "a"]}, {"id": "b"}]
    assert hook_commands({"repos": [{"hooks": hooks}]}) == ["python -m a", ""]
    assert listed_commands('a = [*uv(), "python", "-m", "b"]\nc = ["d"]') == ["uv python -m b"]
    assert listed_commands('a = ["python", "-m", "b"]') == ["python -m b"]
    assert listed_commands('a = [*uv(), "-m", "b"]') == ["uv -m b"]


@pytest.fixture
def mutate() -> ModuleType:
    path = REPO / "scripts" / "mutation" / "mutate.py"
    spec = importlib.util.spec_from_file_location("mutate_under_test", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_mutation_command_isolates_the_python_that_runs_the_tests(mutate: ModuleType) -> None:
    here = Path("a")
    text = mutate.config_text("m.py", "tests", Path("bin/python"), {1}, here, here, ".")
    assert "python" in text
    assert not_isolated(text.replace('\\"', '"')) == []


def test_the_mutation_command_isolates_the_python_that_looks_for_pytest(
    mutate: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    commands: list[list[str]] = []

    def fake(command: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        commands.append(command)
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(mutate.subprocess, "run", fake)
    assert mutate.target_python(sys.executable, {})
    assert [command[1] for command in commands] == ["-I"]
