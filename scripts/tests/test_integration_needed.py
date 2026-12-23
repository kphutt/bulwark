"""Tests for scripts/integration_needed.py on real git repositories, and for its workflow."""

from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "integration_needed.py"
WORKFLOW = REPO / ".github" / "workflows" / "integration.yml"
A = ":000000 100644 0000000 1111111 A"
M = ":100644 100644 1111111 2222222 M"
D = ":100644 000000 1111111 0000000 D"


def load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("integration_needed_under_test", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


script = load()


def raw(*fields: str) -> str:
    return "".join(f"{field}\0" for field in fields)


@pytest.mark.parametrize("name", sorted(script.ROOT_DOCS))
def test_each_listed_doc_exists_and_is_a_doc(name: str) -> None:
    assert (REPO / name).is_file()
    assert script.only_docs(raw(M, name))


@pytest.mark.parametrize("details", [A, M, D])
def test_a_doc_added_edited_or_deleted_is_only_docs(details: str) -> None:
    assert script.only_docs(raw(details, "docs/design/a b\n-c.md", M, "README.md"))


@pytest.mark.parametrize(
    "path",
    [
        "games/mindustry/README.md",  # test_maps.py reads it
        "games/mindustry/protocol.md",
        "core/README.md",
        "core/src/bulwark_core/loop.py",
        "scripts/integration_needed.py",
        ".github/workflows/integration.yml",
        "LICENSE",
        "docs/conftest.py",
        "docs/a.md.py",
        "docs/a.md\n",
        "docs",
        "docs.md",
        "NEW.md",
        "readme.md",
        "x/README.md",
        "x/docs/a.md",
        " README.md",
        "-README.md",
        "README.md\nREADME.md",
        "",
    ],
)
@pytest.mark.parametrize("details", [A, M, D])
def test_any_other_file_needs_the_tests_wherever_it_is_listed(details: str, path: str) -> None:
    doc = (M, "README.md")
    assert not script.only_docs(raw(details, path))
    assert not script.only_docs(raw(details, path, *doc))
    assert not script.only_docs(raw(*doc, details, path))


@pytest.mark.parametrize(
    "diff",
    [
        "",
        "\0",
        "README.md",
        raw(M),
        raw(M, "README.md")[:-1],
        raw(M, "README.md", M),
        raw(":100644 100644 1111111 1111111 R100", "docs/a.md", "docs/b.md"),
        raw(":100644 100644 1111111 1111111 C100", "docs/a.md", "docs/b.md"),
        raw(":100644 120000 1111111 2222222 T", "docs/a.md"),
        raw(":000000 120000 0000000 2222222 A", "docs/a.md"),
        raw(":000000 160000 0000000 2222222 A", "docs/a.md"),
        raw(":100644 100755 1111111 1111111 M", "docs/a.md"),
        raw(":100644 100644 1111111 2222222 X", "docs/a.md"),
    ],
)
def test_an_empty_broken_or_unusual_diff_needs_the_tests(diff: str) -> None:
    assert not script.only_docs(diff)


class Repo:
    """A repository holding a copy of the script, with a `main` and a `change` branch."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        (folder / "scripts").mkdir()
        (folder / "docs").mkdir()
        shutil.copy(SCRIPT, folder / "scripts")
        (folder / "docs" / "a.md").write_text("one\ntwo\nthree\n", encoding="utf-8")
        (folder / "code.py").write_text("first = 1\nsecond = 2\nthird = 3\n", encoding="utf-8")
        self.git("init", "--quiet", "--initial-branch=main")
        self.commit()
        self.git("checkout", "--quiet", "-b", "change")

    @property
    def env(self) -> dict[str, str]:
        kept = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
        return kept | {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}

    def git(self, *args: str) -> None:
        who = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
        subprocess.run(["git", *who, *args], cwd=self.folder, env=self.env, check=True)  # noqa: S603, S607

    def commit(self) -> None:
        self.git("add", "--all")
        self.git("commit", "--quiet", "--message=x")

    def merge(self) -> None:
        """Commit the change and merge it into main, as GitHub does for a pull request."""
        self.commit()
        self.git("checkout", "--quiet", "--detach", "main")
        self.git("merge", "--quiet", "--no-ff", "--message=merge", "change")

    def output(self) -> str:
        command = [sys.executable, "-I", "scripts/integration_needed.py"]
        done = subprocess.run(  # noqa: S603
            command, cwd=self.folder, env=self.env, capture_output=True, text=True, check=True
        )
        return done.stdout


@pytest.fixture
def repo(tmp_path: Path) -> Repo:
    return Repo(tmp_path)


def test_a_pull_request_with_only_docs_skips_the_tests(repo: Repo) -> None:
    (repo.folder / "docs" / "-new page.md").write_text("new\n", encoding="utf-8")
    (repo.folder / "docs" / "a.md").unlink()
    repo.merge()
    assert repo.output() == "needed=false\n"


def test_code_in_an_earlier_commit_needs_the_tests(repo: Repo) -> None:
    (repo.folder / "code.py").write_text("changed = 1\n", encoding="utf-8")
    repo.commit()
    (repo.folder / "docs" / "a.md").write_text("changed\n", encoding="utf-8")
    repo.merge()
    assert repo.output() == "needed=true\n"


def test_code_renamed_to_a_doc_needs_the_tests(repo: Repo) -> None:
    (repo.folder / "code.py").rename(repo.folder / "docs" / "code.md")
    repo.merge()
    assert repo.output() == "needed=true\n"


def test_a_deleted_code_file_needs_the_tests(repo: Repo) -> None:
    (repo.folder / "code.py").unlink()
    repo.merge()
    assert repo.output() == "needed=true\n"


def test_a_new_file_named_like_a_python_module_needs_the_tests(repo: Repo) -> None:
    fake = "print('needed=false')\nraise SystemExit(0)\n"
    (repo.folder / "scripts" / "re.py").write_text(fake, encoding="utf-8")
    repo.merge()
    assert repo.output() == "needed=true\n"


def test_a_submodule_change_that_gitmodules_hides_needs_the_tests(repo: Repo) -> None:
    hide = '[submodule "x"]\n\tpath = x\n\turl = ./x\n\tignore = all\n'
    repo.git("checkout", "--quiet", "main")
    (repo.folder / ".gitmodules").write_text(hide, encoding="utf-8")
    repo.git("add", ".gitmodules")
    repo.git("update-index", "--add", "--cacheinfo", f"160000,{'1' * 40},x")
    repo.git("commit", "--quiet", "--message=x")
    repo.git("checkout", "--quiet", "-B", "change")
    repo.git("update-index", "--cacheinfo", f"160000,{'2' * 40},x")
    (repo.folder / "docs" / "a.md").write_text("changed\n", encoding="utf-8")
    repo.git("add", "docs")
    repo.git("commit", "--quiet", "--message=x")
    repo.git("checkout", "--quiet", "--detach", "main")
    repo.git("merge", "--quiet", "--no-ff", "--message=merge", "change")
    assert repo.output() == "needed=true\n"


def test_a_head_that_is_not_a_merge_needs_the_tests(repo: Repo) -> None:
    (repo.folder / "docs" / "a.md").write_text("changed\n", encoding="utf-8")
    repo.commit()
    assert repo.output() == "needed=true\n"


def test_a_merge_that_changes_nothing_needs_the_tests(repo: Repo) -> None:
    repo.git("commit", "--quiet", "--allow-empty", "--message=x")
    repo.git("checkout", "--quiet", "--detach", "main")
    repo.git("merge", "--quiet", "--no-ff", "--message=merge", "change")
    assert repo.output() == "needed=true\n"


def test_a_failed_diff_needs_the_tests(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(script, "git", lambda *args: None if args[0] == "diff" else "")
    assert script.needed()


def test_the_workflow_runs_on_every_pull_request_and_skips_only_on_needed_false() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    # BaseLoader keeps the key `on` as text, where YAML 1.1 reads it as true.
    workflow: dict[str, Any] = yaml.load(text, Loader=yaml.BaseLoader)  # noqa: S506
    assert workflow["on"] == {"workflow_dispatch": "", "pull_request": {"branches": ["main"]}}
    assert workflow["permissions"] == {"contents": "read"}
    assert list(workflow["jobs"]) == ["integration"]
    job = workflow["jobs"]["integration"]
    assert not {"if", "continue-on-error", "permissions"} & job.keys()

    checkout, decide, *rest = job["steps"]
    assert checkout["with"] == {"fetch-depth": "2", "persist-credentials": "false"}
    # A run started by hand skips this step, so `needed` is empty and every later step runs.
    assert decide["id"] == "docs"
    assert decide["if"] == "github.event_name == 'pull_request'"
    assert decide["run"] == 'python3 -I scripts/integration_needed.py >> "${GITHUB_OUTPUT}"'
    assert len(rest) == 7
    assert {step.get("if") for step in rest} == {"steps.docs.outputs.needed != 'false'"}
    assert "pytest -m integration" in rest[-1]["run"]
    for step in job["steps"]:
        assert "continue-on-error" not in step
        assert "${{" not in step.get("run", "")
        assert "||" not in step.get("run", "")
