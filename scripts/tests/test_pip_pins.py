"""Every pip install step in a workflow must take its packages, by hash, from .github/requirements/.

This reads the text of each `run` step and refuses `pip install`, pipx, `uv tool`, `uv run --with`
and uvx, except the one pinned pip command. It matches by spelling, so it does not see the same
command written in a way it does not know. It does not look at other ways to install or download,
such as `pip download` or an action, at settings that change what pip does, such as a `PIP_`
variable in `env` or setup-python's `pip-version`, or at a script or hook that a step starts. A pull
request that changes a file under .github/ needs a security review, which has to catch those.
"""

from __future__ import annotations

import codecs
import re
from pathlib import Path
from typing import Any

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
WORKFLOWS = sorted((REPO / ".github" / "workflows").glob("*.y*ml"))
FOLDER = REPO / ".github" / "requirements"
LOCKS = sorted(FOLDER.glob("*.txt"))
INSTALL = re.compile(
    r"\bpip[\d.]*\b.*\binstall\b|\bpipx\b|\buvx\b"
    # uv's own options, each with or without a value, can come before the command.
    r"|\buv\s+(?:-\S+\s+(?:[^-\s]\S*\s+)?)*(?:tool\s|run\b[^\n]*\s(?:--with(?:-\w+)?|-w)[\s=])",
    re.DOTALL,
)
# The whole step, so it can't name one more package or turn the hash check off again. Without -I, a
# pip.py at the root of the checkout would run in place of pip.
PINNED_INSTALL = re.compile(
    r'python -I -m pip install --only-binary ":all:" --require-hashes'
    r" -r \.github/requirements/([a-z-]+\.txt)"
)
PINNED_PACKAGE = re.compile(
    r"(?P<pin>[A-Za-z0-9._-]+==[A-Za-z0-9.!+]+)(?: ; [^#]+?)?(?: --hash=sha256:[0-9a-f]{64})+"
)


# pip reads the file in the encoding that a comment like this names. Any other encoding could show
# pip an entry that this test can't see. pip looks at the first two lines, this at all of them.
ENCODING = re.compile(rb"coding[:=]\s*[-\w.]+")


def install_steps(workflow: dict[str, Any]) -> list[str]:
    """Return the text of each step that installs a package."""
    runs = [
        str(step.get("run", "")).strip()
        for job in workflow["jobs"].values()
        for step in job.get("steps", [])
    ]
    return [run for run in runs if INSTALL.search(re.sub(r"\\\r?\n", " ", run))]


def entries(text: str) -> list[str]:
    """Return a requirements file's entries, each on one line, without comments."""
    lines = [line for line in text.splitlines() if not line.lstrip().startswith("#")]
    joined = re.sub(r"\s*\\\n\s*", " ", "\n".join(lines))
    return [line.strip() for line in joined.splitlines() if line.strip()]


def unpinned(data: bytes) -> list[str]:
    """Return every entry that is not one exact version with at least one SHA-256."""
    if not data.isascii() or ENCODING.search(data):
        return ["the file is not plain ASCII, or a comment names an encoding"]
    return [entry for entry in entries(data.decode()) if not PINNED_PACKAGE.fullmatch(entry)]


def test_every_pip_install_in_a_workflow_uses_a_hashed_file() -> None:
    used = set()
    for path in WORKFLOWS:
        for run in install_steps(yaml.safe_load(path.read_text(encoding="utf-8"))):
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
        "pipx install uv",
        "uv tool install pre-commit",
        "uvx pre-commit run",
        "uv --quiet tool run pre-commit",
        "uv --directory a tool install pre-commit",
        "uv run --with uv python -I a.py",
        "uv run -w uv python -I a.py",
        "uv --directory a run --frozen -w uv a",
        "uv --quiet run --frozen \\\n  --with=uv a",
        # The pinned command, but with a pip.py in the checkout able to run in place of pip.
        'python -m pip install --only-binary ":all:" --require-hashes'
        " -r .github/requirements/uv.txt",
        "echo a\npython -m pip \\\n  install uv",
    ],
)
def test_an_install_without_the_hash_check_is_found_and_refused(run: str) -> None:
    assert install_steps({"jobs": {"a": {"steps": [{"uses": "x"}, {"run": run}]}}}) == [run]
    assert not PINNED_INSTALL.fullmatch(run)


@pytest.mark.parametrize(
    "run", ["uv sync --locked", "uv run --frozen python -I -m pytest", "uv --quiet run tool-a"]
)
def test_a_step_that_installs_no_other_package_is_left_alone(run: str) -> None:
    assert install_steps({"jobs": {"a": {"steps": [{"run": run}]}}}) == []


@pytest.mark.parametrize("extra", [" uv", " --no-require-hashes", " || true", "\npip install uv"])
def test_nothing_may_follow_the_pinned_install(extra: str) -> None:
    good = (
        'python -I -m pip install --only-binary ":all:" --require-hashes'
        " -r .github/requirements/uv.txt"
    )
    assert PINNED_INSTALL.fullmatch(good)
    assert not PINNED_INSTALL.fullmatch(good + extra)


@pytest.mark.parametrize("path", LOCKS, ids=lambda path: path.name)
def test_every_package_has_a_hash_and_the_in_file_agrees(path: Path) -> None:
    data = path.read_bytes()
    assert unpinned(data) == []
    found = [PINNED_PACKAGE.fullmatch(entry) for entry in entries(data.decode())]
    pins = {match["pin"] for match in found if match}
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
    assert unpinned(good.encode()) == []
    assert len(unpinned((good + bad + "\n" + good).encode())) == 1


@pytest.mark.parametrize(
    "start",
    [
        b"# coding: utf-7\n",
        b"# a note\n# -*- coding: utf-7 -*-\n",
        b"# vim: set fileencoding=latin-1 :\n",
        b"# coding: utf-8\n",
        codecs.BOM_UTF8,
        codecs.BOM_UTF16_LE,
        codecs.BOM_UTF16_BE,
        codecs.BOM_UTF32_BE,
        "# caf\u00e9\n".encode(),
    ],
)
def test_a_file_that_pip_could_read_in_another_encoding_is_reported(start: bytes) -> None:
    good = f"a==1 \\\n    {HASH}\n".encode()
    assert unpinned(good) == []
    assert len(unpinned(start + good)) == 1


def test_a_line_break_hidden_by_an_encoding_is_reported() -> None:
    good = f"a==1 \\\n    {HASH}\n"
    data = f"# coding: utf-7\n# a note+AAo-b==1 {HASH}\n{good}".encode()
    assert len(entries(data.decode("utf-7"))) == 2
    assert len(entries(data.decode())) == 1
    assert unpinned(data)
