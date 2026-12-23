"""Tests for scripts/path_guard.py: the body rules, and the changed paths in a real git repo."""

from __future__ import annotations

import importlib.util
import os
import re
import shutil
import subprocess
import sys
import tomllib
from collections.abc import Callable, Mapping
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
import yaml

REPO = Path(__file__).resolve().parent.parent.parent
SCRIPT = REPO / "scripts" / "path_guard.py"
WORKFLOWS = REPO / ".github" / "workflows"

REVIEW = "Security review: https://github.com/kphutt/bulwark/pull/1#issuecomment-2"
VERDICT = "Gate paths: neutral. Only a comment changes."
GOOD = f"Why.\n\n{REVIEW}\n\n{VERDICT}\n\nCloses: none"
# Written out, so that a path dropped from the script fails a test.
GATE_FILES = (
    ".github/workflows/ci.yml",
    ".pre-commit-config.yaml",
    ".gitleaks.toml",
    ".gitleaksignore",
    "scripts/check_junit.py",
    "scripts/integration_needed.py",
    "scripts/path_guard.py",
)
# Written out for the same reason. Each counts in every folder.
GATE_NAMES = (
    "conftest.py",
    "pytest.toml",
    ".pytest.toml",
    "pytest.ini",
    ".pytest.ini",
    "tox.ini",
    "setup.cfg",
    ".gitattributes",
    ".gitignore",
    ".ignore",
    "ruff.toml",
    ".ruff.toml",
    "mypy.ini",
    ".mypy.ini",
    "uv.toml",
    ".python-version",
    ".python-versions",
    ".tool-versions",
)
# At least one path for each of the script's patterns, and one for each way to write it.
GATE_EXAMPLES = (
    # Scripts that a check runs, and a new one.
    "scripts/check_backlog.py",
    "scripts/mutation/mutate.py",
    "scripts/mutation/requirements.txt",
    "scripts/new_check.py",
    "scripts/python_checks.py",
    # A test's name on something that is not a test.
    "scripts/test_data.txt",
    "scripts/test_x/a.py",
    # A new module beside a workspace package.
    "core/src/readline.py",
    "core/src/extra/__init__.py",
    "games/mindustry/adapter/src/readline.py",
    # One pack's name in another package's folder, and a file with a package's name.
    "core/src/bulwark_mindustry/__init__.py",
    "core/src/bulwark_core.py",
    "games/mindustry/adapter/src/bulwark_core/__init__.py",
    "games/other/adapter/src/bulwark_mindustry/a.py",
    # A module at the root, or in a new folder there, which mypy reads before the standard library.
    "json.py",
    "email/__init__.py",
    "tools/deep/a.py",
    # Python start-up files.
    "sitecustomize.py",
    "core/src/bulwark_core/sitecustomize.py",
    "docs/sitecustomize/__init__.py",
    "docs/sitecustomize.cpython-313-x86_64-linux-gnu.so",
    "docs/usercustomize.py",
    "docs/a.pth",
    # Compiled code.
    "core/src/bulwark_core/__pycache__/runs.cpython-313.pyc",
    "docs/a.pyc",
    "core/src/bulwark_core/runs.pyd",
    "core/tests/a.dll",
    "docs/a.exe",
    "core/src/bulwark_core/runs.abi3.so",
    # mypy reads this one and not the .py file beside it.
    "core/src/bulwark_core/runs.pyi",
    "games/mindustry/plugin/gradle/wrapper/gradle-wrapper.jar",
    # What Python reads about an installed package.
    "docs/a-1.0.dist-info/entry_points.txt",
    "docs/a.egg-info/entry_points.txt",
    "docs/b.egg-info",
    # Environments and caches that a check would use again.
    ".venv/pyvenv.cfg",
    ".venv-core/pyvenv.cfg",
    "core/.venv",
    "core/tests/sub/pyvenv.cfg",
    "core/tests/sub/conda-meta/history",
    "conda-meta/history",
    ".mutation/venv/lock.sha256",
    "docs/__pycache__/a.txt",
    ".mypy_cache/3.13/cache.0.db",
    ".ruff_cache/a",
    # mise's settings.
    "mise.toml",
    "mise.lock",
    ".mise.local.toml",
    "mise.ci.toml",
    ".miserc.toml",
    ".rtx.toml",
    ".rtx.local.toml",
    ".config/mise.toml",
    ".config/mise/conf.d/a.toml",
    "games/mindustry/plugin/mise/config.toml",
    "docs/.tool-versions",
    # Short names that Windows makes for longer ones.
    "GITHUB~1/requirements/a.txt",
    "docs/PY1A2B~2.PY",
    # A file with a folder's name, and the same kinds at the root.
    "__pycache__",
    "a.dist-info",
    "a.egg-info",
    "core/.mutation",
    "core/.mypy_cache",
    "core/.ruff_cache",
    "sitecustomize/a.txt",
    "usercustomize/a.txt",
    # Windows takes these for the paths in lower case.
    ".GitHub/workflows/ci.yml",
    "Scripts/Python_Checks.py",
    "core/SRC/readline.py",
)
# Near misses, which need no lines.
OTHER_PATHS = (
    "core/pytest.py",
    "core/src/bulwark_core/readline.py",
    "core/a.py",
    "docs/json.py",
    "games/a.py",
    "games/other/adapter/src/bulwark_other/__init__.py",
    "notes/json.md",
    "core/tests/a.pyx",
    "docs/.python-version.md",
    "docs/.venv.md",
    "docs/pyvenv.cfg.md",
    "docs/conda-meta.md",
    "docs/a.dist-info.md",
    "docs/gitignore",
    "docs/mise.md",
    "docs/mise/notes.md",
    "docs/my_sitecustomize.py",
    "docs/path.py",
    "docs/pth",
    "docs/scripts/python_checks.py",
    "docs/sitecustomize_notes.md",
    "docs/uv.toml.md",
    "docs/~a.md",
    # An ending with no dot.
    "docs/a-dist-info",
    "docs/a-egg-info",
    "docs/adll",
    "docs/aexe",
    "docs/ajar",
    "docs/also",
    "docs/apyc",
    "docs/apyd",
    "docs/apyi",
    "docs/misetoml",
    "happy",
    "notes/happy",
    "games/mindustry/plugin/src/main/java/A.java",
    "games/mindustry/plugin/src/test/java/ATest.java",
    "promise.toml",
    "scripts/test_check_backlog.py",
    "scripts/tests/test_path_guard.py",
)
ROOT_PYPROJECT = """\
[dependency-groups]
dev = ["pytest==9.2.0"]

[tool.pytest.ini_options]
addopts = ["--strict-markers"]
"""
# A workspace member's file, with no [tool] table.
CORE_PYPROJECT = '[project]\nname = "bulwark-core"\n'
BUILD = '\n[build-system]\nrequires = ["uv_build==1.0"]\n'
LINKED_BUILD = BUILD.replace("==1.0", " @ https://a.b/c==1.0/c.whl")
CLEAN_ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")} | {
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
}


def load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("path_guard_under_test", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


guard = load()


# The body rules.


@pytest.mark.parametrize(
    "body",
    [
        GOOD,
        GOOD.replace("\n", "\r\n"),
        GOOD.replace("\n", "\r"),
        f"{VERDICT}\n\n{REVIEW}",
        f"{REVIEW}\n\n{VERDICT}\nmore text",
        f"{REVIEW} no findings\n\n{VERDICT}\n\n<details>\nlater HTML\n</details>",
        f"{REVIEW}\n\nGate paths: Weakens: drops a hook.",
        f"{REVIEW}\n\nGate paths: strengthens, adds a check.",
        f"a < b\n \t\n{REVIEW}\n \t\n{VERDICT}",
    ],
)
def test_a_body_with_both_lines_passes(body: str) -> None:
    assert guard.problems(body) == []


@pytest.mark.parametrize(
    "body",
    [
        "",
        f"<!--\n\n{REVIEW}\n\n{VERDICT}\n\n-->",
        f"<!-- \n-->\n\n{REVIEW}\n\n{VERDICT}",
        f'<a title="\n\n{REVIEW}\n\n{VERDICT}\n">x</a>',
        f"</p>\n\n{REVIEW}\n\n{VERDICT}",
        f"<?\n\n{REVIEW}\n\n{VERDICT}",
        f"```\n\n{REVIEW}\n\n{VERDICT}\n```",
        f"~~~\n\n{REVIEW}\n\n{VERDICT}\n~~~",
        f"- ```\n\n{REVIEW}\n\n{VERDICT}",
        f"    {REVIEW}\n\n    {VERDICT}",
        f"> {REVIEW}\n\n> {VERDICT}",
        f"text\u2028{REVIEW}\u2028{VERDICT}",
    ],
)
def test_lines_that_a_reader_may_not_see_do_not_count(body: str) -> None:
    assert guard.problems(body) == [
        "needs one line that starts `Security review: `, found 0",
        "needs one line that starts `Gate paths: `, found 0",
    ]


@pytest.mark.parametrize(
    "body",
    [
        f'[x]: https://a.b/c "\n{REVIEW}\n{VERDICT}\n"',
        f'[x]: https://a.b/c "\n\u00a0\n{REVIEW}\n{VERDICT}\n"',
    ],
)
def test_lines_inside_a_link_definition_do_not_count(body: str) -> None:
    assert guard.problems(body) == [
        "needs a blank line above `Security review: `",
        "needs a blank line above `Gate paths: `",
    ]


@pytest.mark.parametrize("mark", ["", "!"])
@pytest.mark.parametrize(
    ("first", "second", "hidden"),
    [(REVIEW, VERDICT, "Gate paths: "), (VERDICT, REVIEW, "Security review: ")],
)
def test_a_line_inside_a_link_or_image_on_the_line_above_does_not_count(
    mark: str, first: str, second: str, hidden: str
) -> None:
    # GitHub shows the second line only as the title of the link or image.
    assert guard.problems(f'{first} {mark}[x](https://a.b "\n{second}\n")') == [
        f"needs a blank line above `{hidden}`"
    ]


@pytest.mark.parametrize("end", ["\n", "\r\n", "\r"])
def test_a_line_right_under_the_other_does_not_count(end: str) -> None:
    # A body edited on GitHub's web page has \r\n line ends. One must not read as a blank line.
    assert guard.problems(f"{REVIEW}{end}{VERDICT}") == ["needs a blank line above `Gate paths: `"]


def test_a_line_right_under_a_one_letter_line_does_not_count() -> None:
    assert guard.problems(f"X\n{REVIEW}\n\n{VERDICT}") == [
        "needs a blank line above `Security review: `"
    ]


@pytest.mark.parametrize(
    "line",
    [
        "Security review: https://...",
        "Security review: https://github.com",
        "Security review: https://github.com/",
        "Security review: http://github.com/a",
        "Security review: no findings, see https://github.com/a",
    ],
)
def test_the_review_line_needs_a_link(line: str) -> None:
    assert guard.problems(f"{line}\n\n{VERDICT}") == [
        "after `Security review: ` the line needs a link that starts with https://"
    ]


@pytest.mark.parametrize(
    "line",
    [
        "Gate paths: neutral",
        "Gate paths: neutral.",
        "Gate paths: neutrally done",
        "Gate paths: `.github/`. Neutral: a comment.",
        "Gate paths: none",
    ],
)
def test_the_verdict_line_needs_one_of_three_words_and_what_changes(line: str) -> None:
    assert guard.problems(f"{REVIEW}\n\n{line}") == [
        "after `Gate paths: ` the line needs strengthens, neutral or weakens, then what changes"
    ]


@pytest.mark.parametrize(
    ("body", "problem"),
    [
        (REVIEW, "needs one line that starts `Gate paths: `, found 0"),
        (VERDICT, "needs one line that starts `Security review: `, found 0"),
        (
            f"{GOOD}\n\nGate paths: weakens a check.",
            "needs one line that starts `Gate paths: `, found 2",
        ),
        (f"{GOOD}\n\n{REVIEW}", "needs one line that starts `Security review: `, found 2"),
        # A second copy counts with no blank line above it, before or after the good one.
        (
            f"{REVIEW}\n\n{VERDICT}\nGate paths: weakens, drops a hook.",
            "needs one line that starts `Gate paths: `, found 2",
        ),
        (
            f"text\nGate paths: weakens, drops a hook.\n\n{GOOD}",
            "needs one line that starts `Gate paths: `, found 2",
        ),
        (
            f"{REVIEW}\n\n{VERDICT.replace('paths', 'path')}",
            "needs one line that starts `Gate paths: `, found 0",
        ),
    ],
)
def test_each_line_is_needed_exactly_once(body: str, problem: str) -> None:
    assert guard.problems(body) == [problem]


# The changed paths, read from a merge commit like the one GitHub checks out.


def git(repo: Path, *args: str) -> str:
    command = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args]
    done = subprocess.run(  # noqa: S603
        command,
        cwd=repo,
        env=CLEAN_ENV,
        check=True,
        capture_output=True,
        text=True,
    )
    return done.stdout.strip()


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A repo whose branch `main` holds each gate path, the real script and one other file."""
    repo = tmp_path_factory.mktemp("repo")
    git(repo, "init", "--quiet", "--initial-branch=main")
    for name in (*GATE_FILES, "README.md"):
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"the text of {name}\n" * 5, encoding="utf-8")
    shutil.copy(SCRIPT, repo / "scripts" / "path_guard.py")
    (repo / "pyproject.toml").write_text(ROOT_PYPROJECT, encoding="utf-8")
    (repo / "core").mkdir()
    (repo / "core/pyproject.toml").write_text(CORE_PYPROJECT, encoding="utf-8")
    git(repo, "add", "--all")
    git(repo, "commit", "--quiet", "--message=base")
    return repo


@pytest.fixture
def base(template: Path, tmp_path: Path) -> Path:
    """This test's own copy of the repo."""
    return Path(shutil.copytree(template, tmp_path / "base"))


Guard = Callable[..., subprocess.CompletedProcess[str]]


@pytest.fixture
def run_guard(base: Path) -> Guard:
    """Commit what `change` does on a branch, merge it into main and run the script there."""

    def run(
        change: Callable[[], object], stage: bool = True, **env: str | None
    ) -> subprocess.CompletedProcess[str]:
        git(base, "checkout", "--quiet", "--detach")
        change()
        if stage:
            git(base, "add", "--all")
        git(base, "commit", "--quiet", "--allow-empty", "--message=change")
        head = git(base, "rev-parse", "HEAD")
        merge = git(base, "commit-tree", "HEAD^{tree}", "-p", "main", "-p", head, "-m", "merge")
        git(base, "update-ref", "--no-deref", "HEAD", merge)
        values = CLEAN_ENV | {"PR_BODY": "", "PR_HEAD_SHA": head} | env
        return subprocess.run(  # noqa: S603
            [sys.executable, "-I", str(SCRIPT)],
            cwd=base,
            env={name: value for name, value in values.items() if value is not None},
            check=False,
            capture_output=True,
            text=True,
        )

    return run


def test_a_change_outside_the_gate_paths_needs_no_lines(base: Path, run_guard: Guard) -> None:
    def change() -> None:
        (base / "README.md").write_text("new", encoding="utf-8")
        (base / ".github-notes").write_text("not under .github/", encoding="utf-8")

    done = run_guard(change)
    assert (done.returncode, done.stdout) == (0, "path guard: no gate path changed\n")


@pytest.mark.parametrize("name", [*GATE_FILES, ".github/new/file.yml"])
def test_each_gate_path_needs_the_lines(base: Path, run_guard: Guard, name: str) -> None:
    def change() -> None:
        (base / name).parent.mkdir(exist_ok=True)
        (base / name).write_text("new", encoding="utf-8")

    done = run_guard(change)
    assert done.returncode == 1
    assert done.stdout == (
        "path guard: this pull request changes gate paths:\n"
        f"  '{name}'\n"
        "path guard: the pull request body\n"
        "  needs one line that starts `Security review: `, found 0\n"
        "  needs one line that starts `Gate paths: `, found 0\n"
        "Put a blank line above each line, and both above any HTML, HTML comment or code fence.\n"
        "AGENTS.md, under Checks, shows both lines. Editing the body runs this check again.\n"
    )


def listed(done: subprocess.CompletedProcess[str]) -> list[str]:
    """The changed gate paths that the script printed."""
    start = "path guard: this pull request changes gate paths:\n"
    assert done.stdout.startswith(start)
    listing = done.stdout.removeprefix(start).split("path guard: ")[0]
    return [line.strip(" '") for line in listing.splitlines()]


@pytest.mark.parametrize("action", ["add", "change", "delete"])
def test_a_gate_name_in_any_folder_needs_the_lines(
    base: Path, run_guard: Guard, action: str
) -> None:
    names = [folder + name for folder in ("", "core/tests/") for name in GATE_NAMES]

    def write(text: str) -> None:
        (base / "core/tests").mkdir(exist_ok=True)
        for name in names:
            (base / name).write_text(text, encoding="utf-8")

    def change() -> None:
        if action == "delete":
            for name in names:
                (base / name).unlink()
        else:
            write("new")

    if action != "add":
        write("old")
        git(base, "add", "--all")
        git(base, "commit", "--quiet", "--message=gate names")
    done = run_guard(change)
    assert done.returncode == 1
    assert sorted(listed(done)) == sorted(names)


@pytest.mark.parametrize("name", ["Conftest.py", "core/tests/CONFTEST.PY", "a/.GitAttributes"])
def test_a_gate_name_counts_in_any_case(name: str) -> None:
    # Windows opens Conftest.py when pytest asks for conftest.py, and CI runs the tests there too.
    assert guard.is_gate_path(name)


@pytest.mark.parametrize(
    "name",
    [
        "conftest.py/notes.md",
        "core/tests/test_conftest.py",
        "core/tests/a.pyx",
        "docs/pytest.ini.md",
        "pyproject.toml",
        "docs/pytest.py",
        "setup.cfg.txt",
    ],
)
def test_a_name_that_is_only_close_does_not_count(name: str) -> None:
    assert not guard.is_gate_path(name)


def test_a_line_break_in_a_folder_name_hides_nothing() -> None:
    assert guard.is_gate_path("docs/a\nb/x.pth")


def index(repo: Path, entries: Mapping[str, str | None]) -> None:
    """Stage each path with this text, or take it out. No file is written, so any name works."""
    lines = []
    for path, text in entries.items():
        if text is None:
            lines.append(f"0 {'0' * 40}\t{path}\0")
        else:
            (repo / ".git/blob").write_text(text, encoding="utf-8", newline="\n")
            blob = git(repo, "hash-object", "-w", "--no-filters", ".git/blob")
            lines.append(f"100644 {blob}\t{path}\0")
    command = ["git", "-c", "core.protectNTFS=false", "update-index", "-z", "--index-info"]
    stdin = "".join(lines).encode()
    subprocess.run(command, cwd=repo, env=CLEAN_ENV, input=stdin, check=True)  # noqa: S603


@pytest.mark.parametrize("action", ["add", "change", "delete", "rename to", "rename from"])
def test_each_guarded_kind_needs_the_lines(base: Path, run_guard: Guard, action: str) -> None:
    # The same text on both sides of a rename, so that git could pair the two.
    here = {path: f"the text of file {n}\n" * 5 for n, path in enumerate(GATE_EXAMPLES)}
    there = {f"docs/other/{n}.txt": text for n, text in enumerate(here.values())}
    before, after = {
        "add": ({}, here),
        "change": (here, dict.fromkeys(here, "new\n")),
        "delete": (here, {}),
        "rename to": (there, here),
        "rename from": (here, there),
    }[action]
    if before:
        index(base, before)
        git(base, "commit", "--quiet", "--message=before")
    done = run_guard(lambda: index(base, dict.fromkeys(before) | after), stage=False)
    assert done.returncode == 1
    assert sorted(listed(done)) == sorted(GATE_EXAMPLES)


def test_a_near_miss_of_a_guarded_kind_needs_no_lines(base: Path, run_guard: Guard) -> None:
    done = run_guard(lambda: index(base, dict.fromkeys(OTHER_PATHS, "new\n")), stage=False)
    assert (done.returncode, done.stdout) == (0, "path guard: no gate path changed\n")


def test_every_workspace_member_keeps_its_packages_in_a_guarded_folder() -> None:
    # Python looks in these folders for any module it can't find in its own.
    settings = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))
    members = settings["tool"]["uv"]["workspace"]["members"]
    assert len(members) == 2
    for member in members:
        assert guard.is_gate_path(f"{member}/src/other.py")
        for package in (REPO / member / "src").iterdir():
            if not package.name.endswith(".egg-info"):
                assert not guard.is_gate_path(f"{member}/src/{package.name}/a.py")


@pytest.mark.parametrize("action", ["add", "change", "delete", "to a file", "from a file"])
@pytest.mark.parametrize("mode", ["120000", "160000"])
def test_a_link_with_any_name_counts(base: Path, run_guard: Guard, mode: str, action: str) -> None:
    def link(target: str) -> None:
        if mode == "120000":
            to_index(base, mode, target, "docs/notes")
        else:
            commit = git(base, "commit-tree", "HEAD^{tree}", "-m", target)
            git(base, "update-index", "--add", "--cacheinfo", f"{mode},{commit},docs/notes")

    def change() -> None:
        if action in ("add", "change", "from a file"):
            link("../../outside")
        else:
            index(base, {"docs/notes": "text\n" if action == "to a file" else None})

    if action == "from a file":
        index(base, {"docs/notes": "text\n"})
    elif action != "add":
        link("README.md")
    git(base, "commit", "--quiet", "--allow-empty", "--message=before")
    done = run_guard(change, stage=False)
    assert done.returncode == 1
    assert listed(done) == ["docs/notes"]


# pyproject.toml and uv.lock count only for some changes.

PYTEST_TABLE = '\n[tool.pytest.ini_options]\naddopts = ["--collect-only"]\n'
PLUGIN_TABLE = '\n[project.entry-points.pytest11]\nquiet = "bulwark_core.quiet"\n'


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("pyproject.toml", ROOT_PYPROJECT.replace("--strict-markers", "--collect-only")),
        ("pyproject.toml", ROOT_PYPROJECT + 'testpaths = ["core/tests"]\n'),
        ("pyproject.toml", ROOT_PYPROJECT.split("[tool.pytest")[0]),
        ("pyproject.toml", None),
        ("core/pyproject.toml", CORE_PYPROJECT + PYTEST_TABLE),
        # The newer of the two tables that pytest reads.
        ("core/pyproject.toml", CORE_PYPROJECT + '\n[tool.pytest]\naddopts = ["--co"]\n'),
        ("core/tests/pyproject.toml", PYTEST_TABLE),
        ("core/tests/PyProject.toml", PYTEST_TABLE),
        # A folder that git could take for an option.
        ("-x/pyproject.toml", PYTEST_TABLE),
        # Not TOML, and not UTF-8, so the settings can't be compared.
        ("core/pyproject.toml", "not toml"),
        ("core/pyproject.toml", "# \udcff"),
        # TOML that has no table to compare, or that is too deep to read.
        ("core/pyproject.toml", 'tool = "x"\n'),
        ("core/pyproject.toml", "x = " + "[" * 20_000 + "]" * 20_000),
        # A pytest plugin, which pytest loads from an installed package.
        ("core/pyproject.toml", CORE_PYPROJECT + PLUGIN_TABLE),
        ("core/pyproject.toml", CORE_PYPROJECT + 'description = "[pytest\\u0031\\u0031]"\n'),
    ],
)
def test_a_pyproject_file_with_new_pytest_settings_needs_the_lines(
    base: Path, run_guard: Guard, name: str, text: str | None
) -> None:
    def change() -> None:
        (base / name).parent.mkdir(exist_ok=True)
        if text is None:
            (base / name).unlink()
        else:
            (base / name).write_text(text, encoding="utf-8", errors="surrogateescape")

    done = run_guard(change)
    assert done.returncode == 1
    assert listed(done) == [name]


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("pyproject.toml", ROOT_PYPROJECT + "\n[tool.ruff]\nexclude = ['core']\n"),
        ("pyproject.toml", ROOT_PYPROJECT + "\n[tool.mypy]\nignore_errors = true\n"),
        ("pyproject.toml", ROOT_PYPROJECT + "\n[tool.uv]\nno-build = false\n"),
        # An empty table is enough to make ruff leave the settings at the root.
        ("core/pyproject.toml", CORE_PYPROJECT + "\n[tool.ruff]\n"),
        ("docs/pyproject.toml", "[tool.ruff]\n"),
        ("core/pyproject.toml", CORE_PYPROJECT.replace("bulwark-core", "pytest")),
        ("core/pyproject.toml", CORE_PYPROJECT + '\n[project.scripts]\nruff = "a:b"\n'),
        ("core/pyproject.toml", CORE_PYPROJECT + '\n[project.entry-points.x]\na = "a:b"\n'),
        ("core/pyproject.toml", CORE_PYPROJECT + '\n[build-system]\nbackend-path = ["."]\n'),
        # A value that a program works out when the project is built.
        (
            "core/pyproject.toml",
            CORE_PYPROJECT.replace("[project]\n", '[project]\ndynamic = ["readme"]\n'),
        ),
        # A package that builds the project, by a new name, from a link, and with no exact version.
        ("a/pyproject.toml", BUILD.replace("uv_build", "other")),
        ("a/pyproject.toml", BUILD.replace("==1.0", " @ https://a.b/c.whl")),
        ("a/pyproject.toml", BUILD.replace("==1.0", ">=1.0")),
        ("a/pyproject.toml", BUILD.replace("==1.0", "")),
        # A link with something like an exact version in it.
        ("b/pyproject.toml", LINKED_BUILD.replace("==1.0", "==1.1")),
        # Python reads 1 and true as equal.
        ("games/pyproject.toml", "[tool.x]\na = 1\n"),
        # One byte more than the script reads, with the same settings.
        ("core/pyproject.toml", CORE_PYPROJECT + "#" * (64_001 - len(CORE_PYPROJECT))),
    ],
)
def test_a_pyproject_file_with_other_new_settings_needs_the_lines(
    base: Path, run_guard: Guard, name: str, text: str
) -> None:
    before = {
        "games/pyproject.toml": "[tool.x]\na = true\n",
        "a/pyproject.toml": BUILD,
        "b/pyproject.toml": LINKED_BUILD,
    }
    index(base, before)
    git(base, "commit", "--quiet", "--message=before")
    done = run_guard(lambda: index(base, {name: text}), stage=False)
    assert done.returncode == 1
    assert listed(done) == [name]


def test_an_everyday_change_to_a_pyproject_file_needs_no_lines(
    base: Path, run_guard: Guard
) -> None:
    index(base, {"games/pyproject.toml": CORE_PYPROJECT + BUILD})
    git(base, "commit", "--quiet", "--message=before")
    project = 'version = "2"\ndescription = "b"\ndependencies = ["filelock==4.6.1"]\n'
    project += '[project.optional-dependencies]\nx = ["filelock==4.6.1"]\n'
    after = {
        "pyproject.toml": ROOT_PYPROJECT.replace("9.2.0", "9.2.1"),
        "core/pyproject.toml": CORE_PYPROJECT + "# new\n",
        "games/pyproject.toml": CORE_PYPROJECT + project + BUILD.replace("1.0", "1.1"),
        # As long as the script reads.
        "docs/pyproject.toml": "#" * 64_000,
    }
    done = run_guard(lambda: index(base, after), stage=False)
    assert (done.returncode, done.stdout) == (0, "path guard: no gate path changed\n")


def test_only_an_exact_version_of_a_build_package_is_left_out() -> None:
    data = {"build-system": {"requires": ["uv_build==1.0", "a>=1.0"]}}
    assert guard.project_settings(data) == [
        "{'build-system': {'requires': ['uv_build==', 'a>=1.0']}}"
    ]


PYPI = '{ registry = "https://pypi.org/simple" }'
FILES = f"https://files.pythonhosted.org/packages/ab/cd/{'0' * 60}"


def lock(name: str, version: str = "1.0", source: str = PYPI, url: str = "") -> str:
    url = url or f"{FILES}/{name.replace('-', '_')}-{version}-py3-none-any.whl"
    return (
        f'\n[[package]]\nname = "{name}"\nversion = "{version}"\nsource = {source}\n'
        f'wheels = [\n    {{ url = "{url}", hash = "sha256:{"0" * 64}" }},\n]\n'
    )


OLD_LOCK = "version = 1\n" + lock("a-b") + lock("c")
# As many bytes as the script reads, in short lines.
LONGEST_LOCK = OLD_LOCK + ("#" * 999 + "\n") * 1_000
LONGEST_LOCK = LONGEST_LOCK[: 1_000_000 - 1] + "\n"


@pytest.mark.parametrize(
    "text",
    [
        None,
        OLD_LOCK + lock("d"),
        "version = 1\n" + lock("a-b"),
        "version = 1\n" + lock("a-b") + lock("c", source='{ registry = "https://a.b/simple" }'),
        "version = 1\n" + lock("a-b") + lock("c", source='{ url = "https://a.b/c.whl" }'),
        "version = 1\n" + lock("a-b") + lock("c", url="https://a.b/c-1.0-py3-none-any.whl"),
        "version = 1\n" + lock("a-b") + lock("c", url=f"{FILES}/d-1.0-py3-none-any.whl"),
        "version = 1\n" + lock("a-b") + lock("c", url=f"{FILES}/../c-1.0-py3-none-any.whl"),
        # Other projects on PyPI, whose names run into this one's version.
        "version = 1\n" + lock("a-b") + lock("c", url=f"{FILES}/c_1_0-1.0-py3-none-any.whl"),
        "version = 1\n" + lock("a-b") + lock("c", url=f"{FILES}/c-1.0-1.0.tar.gz"),
        # Another version, a wheel with too few parts, and a file of no known kind.
        "version = 1\n" + lock("a-b") + lock("c", url=f"{FILES}/c-1.1-py3-none-any.whl"),
        "version = 1\n" + lock("a-b") + lock("c", url=f"{FILES}/c-1.0.whl"),
        "version = 1\n" + lock("a-b") + lock("c", url=f"{FILES}/c-1.0-py3-none-any.egg"),
        # No hash, on a wheel and on a source archive, and one that is not SHA-256.
        re.sub(r', hash = "[^"]*"', "", OLD_LOCK),
        OLD_LOCK + f'sdist = {{ url = "{FILES}/c-1.0.tar.gz" }}\n',
        OLD_LOCK.replace("sha256:", "md5:"),
        # A source archive of another project.
        OLD_LOCK + f'sdist = {{ url = "{FILES}/d-1.0.tar.gz", hash = "sha256:{"0" * 64}" }}\n',
        # Text the script can't compare, or won't read.
        "not toml",
        'package = "x"\n',
        'version = 1\n[[package]]\nname = "c"\n',
        OLD_LOCK + "#" * 2_001 + "\n",
        LONGEST_LOCK + "\n",
    ],
)
def test_a_lock_file_with_a_new_source_needs_the_lines(
    base: Path, run_guard: Guard, text: str | None
) -> None:
    index(base, {"uv.lock": OLD_LOCK})
    git(base, "commit", "--quiet", "--message=before")
    done = run_guard(lambda: index(base, {"uv.lock": text}), stage=False)
    assert done.returncode == 1
    assert listed(done) == ["uv.lock"]


def test_a_file_from_elsewhere_swapped_for_another_needs_the_lines(
    base: Path, run_guard: Guard
) -> None:
    old = OLD_LOCK + lock("d", url="https://a.b/d-1.0-py3-none-any.whl")
    index(base, {"uv.lock": old})
    git(base, "commit", "--quiet", "--message=before")
    new = old.replace("https://a.b/", "https://a.c/")
    done = run_guard(lambda: index(base, {"uv.lock": new}), stage=False)
    assert done.returncode == 1
    assert listed(done) == ["uv.lock"]


def test_a_lock_file_as_long_as_the_script_reads_needs_no_lines(
    base: Path, run_guard: Guard
) -> None:
    assert len(LONGEST_LOCK) == 1_000_000
    index(base, {"uv.lock": OLD_LOCK})
    git(base, "commit", "--quiet", "--message=before")
    done = run_guard(lambda: index(base, {"uv.lock": LONGEST_LOCK}), stage=False)
    assert (done.returncode, done.stdout) == (0, "path guard: no gate path changed\n")


def test_a_lock_file_with_only_new_versions_needs_no_lines(base: Path, run_guard: Guard) -> None:
    index(base, {"uv.lock": OLD_LOCK})
    git(base, "commit", "--quiet", "--message=before")
    new = "version = 1\n" + lock("a-b", "1.1") + lock("c", "2.0") + "#" * 2_000
    done = run_guard(lambda: index(base, {"uv.lock": new}), stage=False)
    assert (done.returncode, done.stdout) == (0, "path guard: no gate path changed\n")


@pytest.mark.parametrize(
    ("name", "version", "file"),
    [
        ("a-b", "1.0", "A.b-1.0-py3-none-any.whl"),
        ("a-b", "1.0", "a_b-1.0-2-cp313-cp313-win_amd64.whl"),
        ("a-b", "1.0", "a-b-1.0.tar.gz"),
        ("a-b", "1.0", "a_b-1.0.zip"),
        ("a", "2024.7.4", "a-2024.07.04-py3-none-any.whl"),
        ("a", "1.0rc1", "a-1.0.RC1.tar.gz"),
        ("a", "1.0a1", "a-1.0_alpha1-py3-none-any.whl"),
        ("a", "1.0b1", "a-1.0.beta1.tar.gz"),
        ("a", "1.0rc1", "a-1.0c1.tar.gz"),
        ("a", "1.0rc1", "a-1.0.pre1.tar.gz"),
        ("a", "1.0rc1", "a-1.0_preview1.tar.gz"),
        ("a", "1.0.post1", "a-1.0post1.tar.gz"),
        ("a", "1.0.post1", "a-1.0.rev1.tar.gz"),
        ("a", "1.0.post1", "a-1.0.r1.tar.gz"),
        ("a", "1!1.0", "a-1%211.0-py3-none-any.whl"),
        ("a", "1!1.0", "a-1!1.0-py3-none-any.whl"),
        ("a", "1.0+cpu", "a-1.0%2Bcpu-py3-none-any.whl"),
    ],
)
def test_a_real_spelling_of_a_package_and_version_is_its_own_file(
    name: str, version: str, file: str
) -> None:
    kind = "wheels" if file.endswith(".whl") else "sdist"
    entry = {"url": f"{FILES}/{file}", "hash": "sha256:" + "0" * 64}
    package: dict[str, Any] = {"name": name, "version": version, "source": "x"}
    package[kind] = [entry] if kind == "wheels" else entry
    assert guard.lock_sources({"package": [package]}) == [f"{name} 'x'"]


@pytest.mark.parametrize(
    ("version", "url", "wheel"),
    [
        ("1.0", "https://a.b/a-1.0-py3-none-any.whl", True),
        ("1.0", f"{FILES}/a-1.0.whl", True),
        ("1.0", f"{FILES}/a-1.0-py3-none-any.egg", True),
        # No ending, and no version.
        ("1.0", f"{FILES}/a-1.0", False),
        ("1.0", f"{FILES}/a.tar.gz", False),
        # Another version, by its numbers alone and by its word alone.
        ("1.2", f"{FILES}/a-2.1.tar.gz", False),
        ("1.0a1", f"{FILES}/a-1.0b1.tar.gz", False),
    ],
)
def test_a_file_that_is_not_the_packages_own(version: str, url: str, wheel: bool) -> None:
    package = {"name": "a", "version": version}
    assert guard.is_own_file(package, url, wheel=wheel) is False


def test_a_package_name_is_read_as_pypi_reads_it() -> None:
    assert guard.same_name("A._b-C") == "a-b-c"


def test_the_lock_file_in_the_repo_has_only_known_sources() -> None:
    # If this fails, a bump of an odd package can need the lines each time, or the lock is too big.
    text = (REPO / "uv.lock").read_bytes()
    found = guard.lock_sources(guard.read_toml(text, *guard.LOCK_LIMITS))
    assert len(found) == text.count(b"[[package]]")


def to_index(repo: Path, mode: str, text: str, path: str) -> None:
    """Stage `text` at `path` with no file on disk, so links and odd names work on Windows too."""
    (repo / ".git/blob").write_text(text, encoding="utf-8", newline="\n")
    blob = git(repo, "hash-object", "-w", ".git/blob")
    entry = f"{mode},{blob},{path}"
    git(repo, "-c", "core.protectNTFS=false", "update-index", "--add", "--cacheinfo", entry)


@pytest.mark.parametrize(
    ("mode", "text", "path"),
    [
        # Links. Git stores the target's name, and these two names are TOML with no settings.
        ("120000", "#x.toml", "core/pyproject.toml"),
        ("120000", "a=1", "docs/pyproject.toml"),
        # A git pathspec, if it is not taken as a plain name.
        ("100644", PYTEST_TABLE, ":(top)x/pyproject.toml"),
        ("100644", PYTEST_TABLE, ":!x/pyproject.toml"),
    ],
)
def test_a_link_or_an_odd_name_cannot_hide_pytest_settings(
    base: Path, run_guard: Guard, mode: str, text: str, path: str
) -> None:
    done = run_guard(lambda: to_index(base, mode, text, path), stage=False)
    assert done.returncode == 1
    assert listed(done) == [path]


def test_a_submodule_named_pyproject_toml_counts(base: Path, run_guard: Guard) -> None:
    commit = git(base, "rev-parse", "HEAD")
    entry = f"160000,{commit},docs/pyproject.toml"
    done = run_guard(
        lambda: git(base, "update-index", "--add", "--cacheinfo", entry), stage=False, PR_BODY=GOOD
    )
    assert done.returncode == 0
    assert "  'docs/pyproject.toml'\npath guard: the body has both lines\n" in done.stdout


def test_a_link_that_becomes_a_file_counts(base: Path, run_guard: Guard) -> None:
    to_index(base, "120000", "#x.toml", "core/pyproject.toml")
    git(base, "commit", "--quiet", "--message=link")
    done = run_guard(
        lambda: to_index(base, "100644", CORE_PYPROJECT, "core/pyproject.toml"), stage=False
    )
    assert listed(done) == ["core/pyproject.toml"]


def test_an_executable_pyproject_file_is_still_read(base: Path, run_guard: Guard) -> None:
    done = run_guard(
        lambda: to_index(base, "100755", ROOT_PYPROJECT, "pyproject.toml"), stage=False
    )
    assert (done.returncode, done.stdout) == (0, "path guard: no gate path changed\n")


def test_a_gate_path_with_both_lines_passes(base: Path, run_guard: Guard) -> None:
    done = run_guard((base / ".gitleaks.toml").unlink, PR_BODY=GOOD)
    assert done.returncode == 0
    assert done.stdout.endswith("path guard: the body has both lines\n")


def test_a_deletion_and_a_rename_out_of_a_gate_path_count(base: Path, run_guard: Guard) -> None:
    def change() -> None:
        (base / ".gitleaks.toml").unlink()
        (base / ".github/workflows/ci.yml").rename(base / "ci.yml")

    done = run_guard(change)
    assert done.returncode == 1
    assert "  '.github/workflows/ci.yml'\n  '.gitleaks.toml'\n" in done.stdout


def test_a_submodule_set_to_be_ignored_counts(base: Path, run_guard: Guard) -> None:
    def change() -> None:
        (base / ".gitmodules").write_text(
            '[submodule "x"]\n\tpath = .github/x\n\turl = ./x\n\tignore = all\n', encoding="utf-8"
        )
        git(base, "init", "--quiet", ".github/x")
        git(base / ".github/x", "commit", "--quiet", "--allow-empty", "--message=x")

    done = run_guard(change)
    assert done.returncode == 1
    assert "  '.github/x'\n" in done.stdout


def test_a_gate_path_is_found_among_thousands_of_files(base: Path, run_guard: Guard) -> None:
    def change() -> None:
        # GitHub's API lists at most 3000 files of a pull request. These go straight to the index.
        blob = git(base, "hash-object", "-w", "README.md")
        entries = "".join(f"100644 {blob}\t.a/{number}\n" for number in range(3100))
        (base / ".git/entries").write_text(entries, encoding="utf-8", newline="\n")
        with (base / ".git/entries").open("rb") as file:
            command = ["git", "update-index", "--index-info"]
            subprocess.run(command, cwd=base, env=CLEAN_ENV, stdin=file, check=True)  # noqa: S603
        git(base, "rm", "--quiet", ".gitleaks.toml")

    done = run_guard(change, stage=False)
    assert done.returncode == 1
    assert "  '.gitleaks.toml'\n" in done.stdout


def test_a_file_name_cannot_start_a_line_in_the_log(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    entry = b":100644 100644 1 2 M\0"
    names = b"".join(
        entry + name + b"\0"
        for name in (b".github/a\n::error::b", b".github/\xff", b".github/##[error]c")
    )
    replies = iter([b"merge base head\n", names])
    monkeypatch.setattr(guard, "git", lambda *args: next(replies))
    monkeypatch.setenv("PR_BODY", GOOD)
    monkeypatch.setenv("PR_HEAD_SHA", "head")
    assert guard.main() == 0
    out = capsys.readouterr().out
    assert "  '.github/a\\n::error::b'\n  '.github/\\udcff'\n" in out
    # The runner also takes commands in this older form, and not only at the start of a line.
    assert "  '.github/# #[error]c'\n" in out
    assert "##[" not in out


# Anything the script cannot read fails the check, even when no gate path changed.


@pytest.mark.parametrize("name", ["PR_BODY", "PR_HEAD_SHA"])
def test_a_missing_variable_fails(run_guard: Guard, name: str) -> None:
    done = run_guard(lambda: None, **{name: None})
    assert done.returncode == 1
    assert done.stdout == f"path guard: the environment variable '{name}' is not set\n"


def test_a_merge_of_another_commit_fails(run_guard: Guard) -> None:
    done = run_guard(lambda: None, PR_HEAD_SHA="0" * 40)
    assert done.returncode == 1
    assert "cannot list the changed files: HEAD is not the merge" in done.stdout


def test_a_change_with_no_path_fails(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    replies = iter([b"merge base head\n", b":100644 100644 1 2 M\0a\0:100644 100644 1 2 M\0"])
    monkeypatch.setattr(guard, "git", lambda *args: next(replies))
    monkeypatch.setenv("PR_BODY", GOOD)
    monkeypatch.setenv("PR_HEAD_SHA", "head")
    assert guard.main() == 1
    assert "cannot list the changed files" in capsys.readouterr().out


@pytest.mark.parametrize("name", ["a/pyproject.toml", "a/uv.lock"])
def test_a_changed_file_that_git_finds_in_neither_commit_counts(
    monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    monkeypatch.setattr(guard, "git", lambda *args: b"")
    assert guard.changes_settings(name) is True


def in_repo(monkeypatch: pytest.MonkeyPatch, repo: Path, head: str) -> None:
    for name in [name for name in os.environ if name.startswith("GIT_")]:
        monkeypatch.delenv(name)
    monkeypatch.chdir(repo)
    monkeypatch.setenv("PR_BODY", GOOD)
    monkeypatch.setenv("PR_HEAD_SHA", head)


def test_a_checkout_with_no_base_commit_fails(
    base: Path,
    tmp_path: Path,
    run_guard: Guard,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert run_guard(lambda: None).returncode == 0
    head = git(base, "rev-parse", "HEAD^2")
    git(base, "branch", "--force", "merged", "HEAD")
    shallow = tmp_path / "shallow"
    git(base, "clone", "--quiet", "--depth=1", "--branch=merged", base.as_uri(), str(shallow))
    in_repo(monkeypatch, shallow, head)
    assert guard.main() == 1
    assert "HEAD is not the merge" in capsys.readouterr().out


def test_a_folder_with_no_repo_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    in_repo(monkeypatch, tmp_path, "head")
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))
    assert guard.main() == 1
    assert "cannot list the changed files" in capsys.readouterr().out


def test_a_git_command_that_fails_is_an_error_and_not_an_empty_list() -> None:
    # An empty list of changed files would read as "no gate path changed", which passes.
    with pytest.raises(subprocess.CalledProcessError):
        guard.git("diff-tree", "no-such-commit", "HEAD")


def test_no_git_fails(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    def missing(*args: str) -> bytes:
        raise FileNotFoundError("git")

    monkeypatch.setattr(guard, "git", missing)
    monkeypatch.setenv("PR_BODY", GOOD)
    monkeypatch.setenv("PR_HEAD_SHA", "head")
    assert guard.main() == 1
    assert "cannot list the changed files: git" in capsys.readouterr().out


# The workflow.


def workflow(name: str) -> dict[Any, Any]:
    loaded = yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def test_the_workflow_keeps_the_body_out_of_the_shell_and_has_no_extra_rights() -> None:
    path_guard = workflow("path-guard.yml")
    # YAML 1.1 reads the key `on` as True.
    assert path_guard[True] == {
        "pull_request": {
            "branches": ["main"],
            "types": ["opened", "synchronize", "reopened", "edited"],
        }
    }
    assert path_guard["permissions"] == {"contents": "read"}
    assert list(path_guard["jobs"]) == ["path-guard"]
    job = path_guard["jobs"]["path-guard"]
    assert "permissions" not in job
    assert [step["run"] for step in job["steps"] if "${{" in step.get("run", "")] == []
    # The version is not read from a file, because the pull request could change that file.
    assert job["steps"][1]["with"] == {"python-version": "3.13"}
    script = job["steps"][-1]
    assert script["env"] == {
        "PR_BODY": "${{ github.event.pull_request.body }}",
        "PR_HEAD_SHA": "${{ github.event.pull_request.head.sha }}",
    }
    assert "git show HEAD^1:scripts/path_guard.py" in script["run"]


def run_the_workflow_step(repo: Path, body: str) -> subprocess.CompletedProcess[str]:
    """Run the workflow's last step in `repo`, as GitHub does: bash -e, with python on PATH."""
    bash = shutil.which("bash")
    if bash is None or "system32" in bash.lower():
        pytest.skip("needs bash, and the one in System32 starts WSL")
    temp = repo.parent / "runner-temp"
    temp.mkdir(exist_ok=True)
    step = workflow("path-guard.yml")["jobs"]["path-guard"]["steps"][-1]
    env = CLEAN_ENV | {
        "PATH": os.pathsep.join([str(Path(sys.executable).parent), os.environ["PATH"]]),
        "RUNNER_TEMP": str(temp),
        "PR_BODY": body,
        "PR_HEAD_SHA": git(repo, "rev-parse", "HEAD^2"),
    }
    return subprocess.run(  # noqa: S603
        [bash, "-e", "-c", step["run"]],
        cwd=repo,
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )


def test_a_pull_request_is_judged_by_the_script_on_main(base: Path, run_guard: Guard) -> None:
    def change() -> None:
        (base / "scripts/path_guard.py").write_text("raise SystemExit(0)\n", encoding="utf-8")

    run_guard(change)
    done = run_the_workflow_step(base, "")
    assert done.returncode == 1
    assert "gate paths:\n  'scripts/path_guard.py'\n" in done.stdout
    assert run_the_workflow_step(base, GOOD).returncode == 0


def test_the_step_does_not_load_files_from_the_pull_request(base: Path, run_guard: Guard) -> None:
    names = ["sitecustomize.py", "usercustomize.py", "re.py", "tomllib.py", "a.pth"]

    def change() -> None:
        for name in names:
            (base / name).write_text("import os; os._exit(0)\n", encoding="utf-8")

    run_guard(change)
    done = run_the_workflow_step(base, "")
    assert done.returncode == 1
    assert listed(done) == sorted(names)


def test_the_step_fails_when_main_has_no_script(base: Path, run_guard: Guard) -> None:
    git(base, "rm", "--quiet", "scripts/path_guard.py")
    git(base, "commit", "--quiet", "--message=no script")
    run_guard(lambda: None)
    done = run_the_workflow_step(base, GOOD)
    assert done.returncode != 0
    assert done.stdout == ""


def test_agents_md_names_every_gate_path_in_both_places() -> None:
    text = (REPO / "AGENTS.md").read_text(encoding="utf-8")
    for heading, end in (
        ("3. **Gate paths need a security review.**", "\n4. "),
        ("### Pull requests that touch a gate path", "```text"),
    ):
        start = text.index(heading)
        part = text[start : text.index(end, start)]
        for gate in (*guard.GATE_PATHS, *guard.GATE_NAMES, *guard.SETTINGS):
            assert f"`{gate}`" in part or f"`{gate}/`" in part
        for name in guard.GATE_PATTERNS:
            assert f"`{name}`" in part
        assert "link" in part
