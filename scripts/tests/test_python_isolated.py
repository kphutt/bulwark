"""Every Python that a hook or a workflow starts must run with -I, right after its name.

Without it, Python looks for modules in the current folder, or in the folder of the script it runs,
before its own. A file in the checkout could then run in place of a tool or a standard module.

This reads the workflows' `run` steps, the hooks' commands and the commands in
scripts/python_checks.py. It does not look at what those commands start in turn.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Any

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
WORKFLOWS = sorted((REPO / ".github" / "workflows").glob("*.y*ml"))
# Python's name, with or without a folder, then an argument. `--python <path>` is an option.
OPEN = re.compile(r"(?<![\w-])python[\d.]*(?:\.exe)?[\"']?[ \t]+(?!-I\s)\S.*")


def not_isolated(command: str) -> list[str]:
    """Return each place where a shell command starts Python without -I as its first option."""
    return OPEN.findall(re.sub(r"\\\r?\n", " ", command))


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
    """Return each list in a script that names Python, as one line."""
    lists = [
        [item.value if isinstance(item, ast.Constant) else "?" for item in node.elts]
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.List)
    ]
    return [" ".join(map(str, words)) for words in lists if "python" in words]


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda path: path.name)
def test_every_python_in_a_workflow_is_isolated(path: Path) -> None:
    commands = run_steps(yaml.safe_load(path.read_text(encoding="utf-8")))
    assert commands
    assert [bad for command in commands for bad in not_isolated(command)] == []


def test_every_python_in_a_hook_is_isolated() -> None:
    config = yaml.safe_load((REPO / ".pre-commit-config.yaml").read_text(encoding="utf-8"))
    commands = hook_commands(config)
    assert any("python -" in command for command in commands)
    assert [bad for command in commands for bad in not_isolated(command)] == []


def test_every_python_that_python_checks_starts_is_isolated() -> None:
    commands = listed_commands((REPO / "scripts" / "python_checks.py").read_text(encoding="utf-8"))
    assert len(commands) == 2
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
        "ruff check",
    ],
)
def test_an_isolated_python_or_none_is_accepted(command: str) -> None:
    assert not_isolated(command) == []


def test_the_readers_see_args_and_lists() -> None:
    hooks = [{"id": "a", "entry": "python", "args": ["-m", "a"]}, {"id": "b"}]
    assert hook_commands({"repos": [{"hooks": hooks}]}) == ["python -m a", ""]
    assert listed_commands('a = [*uv(), "python", "-m", "b"]\nc = ["d"]') == ["? python -m b"]
