"""Tests for scripts/python_checks.py, with a fake subprocess.run so no real command runs."""

from __future__ import annotations

import importlib.util
import runpy
import subprocess
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "python_checks.py"


def load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("python_checks_under_test", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeRun:
    """Stands in for subprocess.run: records each call and returns the next scripted code."""

    def __init__(self, codes: list[int]) -> None:
        self.codes = list(codes)
        self.calls: list[dict[str, Any]] = []

    def __call__(self, command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        self.calls.append({"command": command, **kwargs})
        return subprocess.CompletedProcess(command, self.codes.pop(0))


@pytest.fixture
def checks(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    module = load()
    monkeypatch.setattr(module, "uv", lambda: ["UV"])
    return module


def install(monkeypatch: pytest.MonkeyPatch, module: ModuleType, codes: list[int]) -> FakeRun:
    fake = FakeRun(codes)
    monkeypatch.setattr(module.subprocess, "run", fake)
    return fake


CORE_COMMAND = [
    "UV",
    "run",
    "--frozen",
    "--package",
    "bulwark-core",
    "--exact",
    "--group",
    "dev",
    "python",
    "-I",
    "-m",
    "pytest",
    "-q",
    "core/tests",
]


@pytest.mark.parametrize("code", [0, 1, 5])
def test_core_alone_runs_one_command_and_returns_its_code(
    monkeypatch: pytest.MonkeyPatch, checks: ModuleType, code: int
) -> None:
    fake = install(monkeypatch, checks, [code])
    assert checks.core_alone() == code
    assert len(fake.calls) == 1
    assert fake.calls[0]["command"] == CORE_COMMAND
    assert fake.calls[0]["cwd"] == checks.REPO
    assert fake.calls[0]["check"] is False


def test_core_alone_uses_its_own_environment_folder(
    monkeypatch: pytest.MonkeyPatch, checks: ModuleType
) -> None:
    monkeypatch.setenv("VIRTUAL_ENV", "somewhere")
    monkeypatch.setenv("BULWARK_TEST_MARKER", "kept")
    fake = install(monkeypatch, checks, [0])
    checks.core_alone()
    env = fake.calls[0]["env"]
    assert env["BULWARK_TEST_MARKER"] == "kept"
    assert env["UV_PROJECT_ENVIRONMENT"] == str(checks.REPO / ".venv-core")
    assert "VIRTUAL_ENV" not in env


def test_audit_exports_then_audits_and_passes_when_both_pass(
    monkeypatch: pytest.MonkeyPatch, checks: ModuleType
) -> None:
    fake = install(monkeypatch, checks, [0, 0])
    assert checks.audit() == 0
    assert len(fake.calls) == 2
    export, pip_audit = (call["command"] for call in fake.calls)
    requirements = export[-1]
    assert export == [
        "UV",
        "export",
        "--frozen",
        "--quiet",
        "--format",
        "requirements.txt",
        "--all-packages",
        "--all-groups",
        "--no-emit-workspace",
        "--output-file",
        requirements,
    ]
    assert Path(requirements).name == "requirements.txt"
    assert pip_audit == [
        "UV",
        "run",
        "--frozen",
        "python",
        "-I",
        "-m",
        "pip_audit",
        "--requirement",
        requirements,
        "--require-hashes",
        "--disable-pip",
        "--progress-spinner",
        "off",
    ]
    assert all(call["cwd"] == checks.REPO for call in fake.calls)
    assert all(call["env"] is None for call in fake.calls)
    assert all(call["check"] is False for call in fake.calls)


def test_audit_stops_and_returns_the_export_code_when_export_fails(
    monkeypatch: pytest.MonkeyPatch, checks: ModuleType
) -> None:
    fake = install(monkeypatch, checks, [3])
    assert checks.audit() == 3
    assert len(fake.calls) == 1
    assert fake.calls[0]["command"][1] == "export"


@pytest.mark.parametrize("code", [1, 2])
def test_audit_returns_the_pip_audit_code_when_it_fails(
    monkeypatch: pytest.MonkeyPatch, checks: ModuleType, code: int
) -> None:
    fake = install(monkeypatch, checks, [0, code])
    assert checks.audit() == code
    assert len(fake.calls) == 2


@pytest.mark.parametrize(("mode", "expected"), [("core-alone", 7), ("audit", 9)])
def test_main_runs_the_named_mode_and_returns_its_code(
    monkeypatch: pytest.MonkeyPatch, checks: ModuleType, mode: str, expected: int
) -> None:
    monkeypatch.setitem(checks.CHECKS, "core-alone", lambda: 7)
    monkeypatch.setitem(checks.CHECKS, "audit", lambda: 9)
    assert checks.main([mode]) == expected


def test_checks_maps_each_mode_to_its_function(checks: ModuleType) -> None:
    assert {"core-alone": checks.core_alone, "audit": checks.audit} == checks.CHECKS


@pytest.mark.parametrize("argv", [[], ["nope"], ["audit", "extra"]])
def test_main_rejects_bad_arguments_without_running_anything(
    monkeypatch: pytest.MonkeyPatch,
    checks: ModuleType,
    capsys: pytest.CaptureFixture[str],
    argv: list[str],
) -> None:
    fake = install(monkeypatch, checks, [])
    assert checks.main(argv) == 2
    assert fake.calls == []
    assert "usage:" in capsys.readouterr().err


@pytest.mark.parametrize(("mode", "codes"), [("core-alone", [4]), ("audit", [0, 4])])
def test_script_exits_with_the_code_of_the_failed_command(
    monkeypatch: pytest.MonkeyPatch, mode: str, codes: list[int]
) -> None:
    monkeypatch.setattr(subprocess, "run", FakeRun(codes))
    monkeypatch.setattr("shutil.which", lambda _: "UV")
    monkeypatch.setattr("sys.argv", [str(SCRIPT), mode])
    with pytest.raises(SystemExit) as stopped:
        runpy.run_path(str(SCRIPT), run_name="__main__")
    assert stopped.value.code == 4


def test_uv_uses_the_one_beside_python_then_path_and_fails_when_missing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    module = load()
    monkeypatch.setattr("sys.executable", str(tmp_path / "python"))
    monkeypatch.setattr("shutil.which", lambda _: None)
    with pytest.raises(SystemExit) as stopped:
        module.uv()
    assert str(stopped.value.code).startswith("error: uv is not installed")
    monkeypatch.setattr("shutil.which", lambda _: "UV")
    assert module.uv() == ["UV"]
    beside = tmp_path / ("uv.exe" if module.os.name == "nt" else "uv")
    beside.touch()
    assert module.uv() == [str(beside)]
