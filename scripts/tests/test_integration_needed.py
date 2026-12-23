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
    assert script.only_docs(diff) is False


def test_a_doc_name_that_is_not_utf8_is_read(monkeypatch: pytest.MonkeyPatch) -> None:
    # Windows cannot hold such a file name, so git's answer is made up.
    done = subprocess.CompletedProcess(["git"], 0, stdout=M.encode() + b"\0docs/\xff.md\0")
    monkeypatch.setattr(script.subprocess, "run", lambda *_, **__: done)
    assert script.only_docs(script.git("diff"))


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
        # The copy sits outside the repo, as the workflow's does, so the script must find the repo
        # from the working directory.
        copy = self.folder.parent / "copy" / "integration_needed.py"
        copy.parent.mkdir(exist_ok=True)
        shutil.copy(SCRIPT, copy)
        command = [sys.executable, "-I", str(copy)]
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


def load_workflow() -> dict[str, Any]:
    text = WORKFLOW.read_text(encoding="utf-8")
    # BaseLoader keeps the key `on` as text, where YAML 1.1 reads it as true.
    return yaml.load(text, Loader=yaml.BaseLoader)  # type: ignore[no-any-return]  # noqa: S506


def decide_step() -> str:
    return str(load_workflow()["jobs"]["integration"]["steps"][1]["run"])


def run_decide_step(repo: Repo) -> subprocess.CompletedProcess[str]:
    """Run the workflow's deciding step in `repo`, as GitHub does: bash -e, python3 on PATH."""
    bash = shutil.which("bash")
    if bash is None or "system32" in bash.lower():
        pytest.skip("needs bash, and the one in System32 starts WSL")
    temp = repo.folder.parent / "runner-temp"
    temp.mkdir(exist_ok=True)
    out = temp / "output"
    out.write_text("", encoding="utf-8")
    bin_dir = temp / "bin"
    bin_dir.mkdir(exist_ok=True)
    shim = bin_dir / "python3"
    shim.write_text(f'#!/bin/sh\nexec "{Path(sys.executable).as_posix()}" "$@"\n', encoding="utf-8")
    shim.chmod(0o755)
    env = repo.env | {
        "PATH": os.pathsep.join([str(bin_dir), os.environ["PATH"]]),
        "RUNNER_TEMP": str(temp),
        "GITHUB_OUTPUT": str(out),
    }
    return subprocess.run(  # noqa: S603
        [bash, "-e", "-c", decide_step()],
        cwd=repo.folder,
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )


def written(repo: Repo) -> str:
    return (repo.folder.parent / "runner-temp" / "output").read_text(encoding="utf-8")


def test_the_step_runs_the_script_on_the_base_and_not_the_pull_requests_copy(repo: Repo) -> None:
    fake = "print('needed=false')\n"
    (repo.folder / "scripts" / "integration_needed.py").write_text(fake, encoding="utf-8")
    repo.merge()
    done = run_decide_step(repo)
    assert done.returncode == 0
    assert written(repo) == "needed=true\n"


def test_the_step_skips_for_a_docs_only_pull_request(repo: Repo) -> None:
    (repo.folder / "docs" / "a.md").write_text("changed\n", encoding="utf-8")
    repo.merge()
    assert run_decide_step(repo).returncode == 0
    assert written(repo) == "needed=false\n"


def test_the_step_runs_the_tests_when_the_base_has_no_script(repo: Repo) -> None:
    repo.git("checkout", "--quiet", "main")
    repo.git("rm", "--quiet", "scripts/integration_needed.py")
    repo.git("commit", "--quiet", "--message=no script")
    repo.git("checkout", "--quiet", "change")
    (repo.folder / "docs" / "a.md").write_text("changed\n", encoding="utf-8")
    repo.commit()
    repo.git("checkout", "--quiet", "--detach", "main")
    repo.git("merge", "--quiet", "--no-ff", "--message=merge", "change")
    assert run_decide_step(repo).returncode == 0
    assert written(repo) == "needed=true\n"


def test_the_step_fails_and_does_not_skip_when_git_cannot_read_the_base(repo: Repo) -> None:
    # A single commit has no HEAD^1, so git fails for a reason other than a missing file.
    repo.git("checkout", "--quiet", "main")
    done = run_decide_step(repo)
    assert done.returncode != 0
    assert "needed=false" not in written(repo)


KNOWN_STEP_KEYS = {"name", "id", "if", "uses", "with", "env", "run", "working-directory"}
PYTEST_COMMAND = (
    "mise exec -- uv run --frozen python -I -m pytest -m integration "
    "-p debugging --pdbcls=builtins:no_debugger -ra "
    '--durations=20 --junitxml="${RUNNER_TEMP}/integration-junit.xml"'
)
NEEDED = "steps.docs.outputs.needed != 'false'"
# The whole deciding step. It can skip every test, so a change to it must be made here too.
DECIDE_STEP = {
    "name": "Check whether only docs changed",
    "id": "docs",
    "if": "github.event_name == 'pull_request'",
    "run": """\
listed="$(git ls-tree --name-only HEAD^1 -- scripts/integration_needed.py)"
if [ -z "${listed}" ]
then
  echo "needed=true" >> "${GITHUB_OUTPUT}"
else
  git show HEAD^1:scripts/integration_needed.py > "${RUNNER_TEMP}/integration_needed.py"
  python3 -I "${RUNNER_TEMP}/integration_needed.py" >> "${GITHUB_OUTPUT}"
fi
""",
}


def test_the_deciding_step_is_exactly_this_text() -> None:
    assert load_workflow()["jobs"]["integration"]["steps"][1] == DECIDE_STEP


def test_a_push_to_main_always_gets_a_run_of_its_own() -> None:
    workflow = load_workflow()
    assert workflow["on"]["push"] == {"branches": ["main"]}
    # Only a pull request shares a group, and so only a pull request's run can be cancelled.
    assert workflow["concurrency"] == {
        "group": "${{ github.workflow }}-"
        "${{ github.event_name == 'pull_request' && github.ref || github.run_id }}",
        "cancel-in-progress": "true",
    }


def test_the_workflow_runs_on_every_pull_request_and_skips_only_on_needed_false() -> None:
    workflow = load_workflow()
    assert workflow["on"] == {
        "workflow_dispatch": "",
        "push": {"branches": ["main"]},
        "pull_request": {"branches": ["main"]},
    }
    assert workflow["permissions"] == {"contents": "read"}
    # No workflow-level env or defaults, which could change how a step runs or hide a failure.
    assert set(workflow) == {"name", "on", "permissions", "concurrency", "jobs"}
    assert list(workflow["jobs"]) == ["integration"]
    job = workflow["jobs"]["integration"]
    # No job-level env, defaults, if, continue-on-error or permissions either.
    assert set(job) == {"runs-on", "timeout-minutes", "steps"}

    checkout, _decide, summary, *rest = job["steps"]
    assert checkout["with"] == {"fetch-depth": "2", "persist-credentials": "false"}
    # A push to main and a run started by hand skip the deciding step, so `needed` is empty and
    # every later step but the summary runs.
    assert summary["if"] == "steps.docs.outputs.needed == 'false'"
    assert summary["run"] == (
        'echo "Integration tests skipped: only docs changed." >> "${GITHUB_STEP_SUMMARY}"\n'
    )
    assert len(rest) == 8
    assert {step.get("if") for step in rest} == {NEEDED}
    # The whole command, so nothing after it, such as `; true`, can hide a failure.
    assert rest[-2]["run"] == PYTEST_COMMAND
    assert rest[-1]["run"] == (
        'python -I scripts/check_junit.py "${RUNNER_TEMP}/integration-junit.xml" 223 '
        '>> "${GITHUB_STEP_SUMMARY}"'
    )
    for step in job["steps"]:
        # `shell` and `continue-on-error` are not known keys, so a new one fails here.
        assert set(step) <= KNOWN_STEP_KEYS
        run = step.get("run", "")
        assert "${{" not in run
        assert not any(token in run for token in ("||", ";", "set +e"))
    # Only the mise step sets env, and only its two pins.
    assert {step["name"]: set(step["env"]) for step in job["steps"] if "env" in step} == {
        "Install mise": {"MISE_VERSION", "MISE_SHA256"}
    }
