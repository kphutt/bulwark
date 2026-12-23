"""Every package a workflow installs with pip must be pinned by hash in .github/requirements/."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
WORKFLOWS = sorted((REPO / ".github" / "workflows").glob("*.y*ml"))
FOLDER = REPO / ".github" / "requirements"
LOCKS = sorted(FOLDER.glob("*.txt"))
PIP_INSTALL = re.compile(r"\bpip[\d.]*\b.*\binstall\b", re.DOTALL)
# The whole step, so it can't name one more package or turn the hash check off again.
PINNED_INSTALL = re.compile(
    r'python -m pip install --only-binary ":all:" --require-hashes'
    r" -r \.github/requirements/([a-z-]+\.txt)"
)
PINNED_PACKAGE = re.compile(
    r"(?P<pin>[A-Za-z0-9._-]+==[A-Za-z0-9.!+]+)(?: ; [^#]+?)?(?: --hash=sha256:[0-9a-f]{64})+"
)


def pip_steps(workflow: dict[str, Any]) -> list[str]:
    """Return the text of each step that installs with pip."""
    runs = [
        str(step.get("run", "")).strip()
        for job in workflow["jobs"].values()
        for step in job.get("steps", [])
    ]
    return [run for run in runs if PIP_INSTALL.search(run)]


def entries(text: str) -> list[str]:
    """Return a requirements file's entries, each on one line, without comments."""
    lines = [line for line in text.splitlines() if not line.lstrip().startswith("#")]
    joined = re.sub(r"\s*\\\n\s*", " ", "\n".join(lines))
    return [line.strip() for line in joined.splitlines() if line.strip()]


def unpinned(text: str) -> list[str]:
    """Return every entry that is not one exact version with at least one SHA-256."""
    return [entry for entry in entries(text) if not PINNED_PACKAGE.fullmatch(entry)]


def test_every_pip_install_in_a_workflow_uses_a_hashed_file() -> None:
    used = set()
    for path in WORKFLOWS:
        for run in pip_steps(yaml.safe_load(path.read_text(encoding="utf-8"))):
            match = PINNED_INSTALL.fullmatch(run)
            assert match, f"{path.name}: {run!r} is not the pinned install"
            used.add(match.group(1))
    assert used == {path.name for path in LOCKS} == {"pre-commit.txt", "uv.txt"}


@pytest.mark.parametrize(
    "run",
    [
        "python -m pip install uv==0.13.14",
        "pip install -r .github/requirements/uv.txt",
        "pip3.13 --quiet install uv",
        "uv pip install uv",
        "echo a\npython -m pip \\\n  install uv",
    ],
)
def test_an_install_without_the_hash_check_is_found_and_refused(run: str) -> None:
    assert pip_steps({"jobs": {"a": {"steps": [{"uses": "x"}, {"run": run}]}}}) == [run]
    assert not PINNED_INSTALL.fullmatch(run)


@pytest.mark.parametrize("extra", [" uv", " --no-require-hashes", " || true", "\npip install uv"])
def test_nothing_may_follow_the_pinned_install(extra: str) -> None:
    good = (
        'python -m pip install --only-binary ":all:" --require-hashes'
        " -r .github/requirements/uv.txt"
    )
    assert PINNED_INSTALL.fullmatch(good)
    assert not PINNED_INSTALL.fullmatch(good + extra)


@pytest.mark.parametrize("path", LOCKS, ids=lambda path: path.name)
def test_every_package_has_a_hash_and_the_in_file_agrees(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    assert unpinned(text) == []
    pins = {match["pin"] for entry in entries(text) if (match := PINNED_PACKAGE.fullmatch(entry))}
    asked = set(entries(path.with_suffix(".in").read_text(encoding="utf-8")))
    # An edit to the .in file does nothing until the .txt file is compiled again.
    assert asked
    assert asked <= pins


HASH = f"--hash=sha256:{'a' * 64}"


@pytest.mark.parametrize(
    "bad",
    [
        "b==1",
        "b==1 ; sys_platform == 'win32'",
        f"b>=1 \\\n    {HASH}",
        f"b \\\n    {HASH}",
        f"b==1 \\\n    {HASH[:-1]}",
        f"b==1 \\\n    # {HASH}",
        "--index-url https://example.com/simple",
        "-r other.txt",
    ],
)
def test_an_entry_without_an_exact_version_and_a_hash_is_reported(bad: str) -> None:
    good = f"# a note\na==1.0 ; python_version < '4' \\\n    {HASH} \\\n    {HASH}\n    # via c\n"
    assert unpinned(good) == []
    assert len(unpinned(good + bad + "\n" + good)) == 1
