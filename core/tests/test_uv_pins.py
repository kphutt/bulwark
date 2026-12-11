"""The uv the hooks install must equal the uv_build backend every workspace member pins.

uv bundles a build backend of its own version. When a member pins `uv_build` to any other
version, uv downloads that wheel from PyPI into every fresh build environment, and uv.lock does
not hash it. Dependabot bumps the `uv_build` pins but not the hooks' uv, so this test fails the
build when the two drift apart. It reads the hook config as YAML and the members from the root
pyproject's workspace list, and it fails on anything it cannot read, never skips it.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path
from typing import Any

import yaml

REPO = Path(__file__).resolve().parents[2]
NAME = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)")
EXACT = re.compile(r"^\s*[A-Za-z0-9._-]+\s*==\s*([^\s,;]+)\s*$")


def exact_pins(requirements: list[Any], package: str, where: str) -> tuple[list[str], list[str]]:
    """Return (versions, errors) for every requirement that names the package.

    A requirement for the package that is not an exact `==` pin is an error.
    """
    versions: list[str] = []
    errors: list[str] = []
    for req in requirements:
        match = NAME.match(str(req))
        if match is None or match.group(1).lower().replace("_", "-") != package:
            continue
        pinned = EXACT.match(str(req))
        if pinned is None:
            errors.append(f"{where}: {req!r} is not an exact pin")
        else:
            versions.append(pinned.group(1))
    return versions, errors


def drift(root: Path) -> list[str]:
    """Return every problem found under root: unreadable pins, missing pins, or disagreement."""
    errors: list[str] = []
    hook_versions: list[str] = []
    config = yaml.safe_load((root / ".pre-commit-config.yaml").read_text(encoding="utf-8"))
    for repo in config.get("repos", []):
        for hook in repo.get("hooks", []):
            found, bad = exact_pins(
                hook.get("additional_dependencies") or [], "uv", f"hook {hook.get('id')}"
            )
            hook_versions += found
            errors += bad
    if not hook_versions:
        errors.append("no hook pins uv")

    workspace = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    members = workspace.get("tool", {}).get("uv", {}).get("workspace", {}).get("members", [])
    if not members:
        errors.append("the root pyproject lists no workspace members")
    backend_versions: dict[str, list[str]] = {}
    for member in members:
        path = root / member / "pyproject.toml"
        requires = tomllib.loads(path.read_text(encoding="utf-8")).get("build-system", {})
        found, bad = exact_pins(requires.get("requires", []), "uv-build", member)
        errors += bad
        if not found and not bad:
            errors.append(f"{member}: no uv_build pin in build-system.requires")
        backend_versions[member] = found

    versions = {*hook_versions, *(v for vs in backend_versions.values() for v in vs)}
    if len(versions) > 1:
        errors.append(
            f"uv pins disagree: hooks {sorted(set(hook_versions))}, members {backend_versions}"
        )
    return errors


def test_hooks_uv_matches_every_uv_build_pin() -> None:
    assert drift(REPO) == []


def write_repo(root: Path, hook_deps: str, backend: str = "0.13.9") -> None:
    """Write a minimal config with one good hook, one hook under test and one member."""
    (root / ".pre-commit-config.yaml").write_text(
        "repos:\n- repo: local\n  hooks:\n"
        '  - id: a\n    additional_dependencies: ["uv==0.13.9"]\n'
        f"  - id: b\n    additional_dependencies: {hook_deps}\n",
        encoding="utf-8",
    )
    (root / "pyproject.toml").write_text(
        '[tool.uv.workspace]\nmembers = ["core"]\n', encoding="utf-8"
    )
    (root / "core").mkdir(exist_ok=True)
    (root / "core" / "pyproject.toml").write_text(
        f'[build-system]\nrequires = ["uv_build=={backend}"]\n', encoding="utf-8"
    )


def test_agreeing_pins_pass(tmp_path: Path) -> None:
    write_repo(tmp_path, '["uv==0.13.9", "pyyaml==6.0.3"]')
    assert drift(tmp_path) == []


def test_backend_mismatch_fails(tmp_path: Path) -> None:
    write_repo(tmp_path, '["uv==0.13.9"]', backend="0.13.10")
    assert any("disagree" in e for e in drift(tmp_path))


def test_uv_beside_another_dependency_fails(tmp_path: Path) -> None:
    write_repo(tmp_path, '["uv==0.13.8", "pyyaml==6.0.3"]')
    assert any("disagree" in e for e in drift(tmp_path))


def test_uv_in_a_block_list_fails(tmp_path: Path) -> None:
    write_repo(tmp_path, "\n    - uv==0.13.8")
    assert any("disagree" in e for e in drift(tmp_path))


def test_unpinned_uv_fails(tmp_path: Path) -> None:
    write_repo(tmp_path, '["uv>=0.13"]')
    assert any("not an exact pin" in e for e in drift(tmp_path))


def test_spaced_backend_pin_is_read(tmp_path: Path) -> None:
    write_repo(tmp_path, '["uv==0.13.9"]', backend="0.13.9")
    (tmp_path / "core" / "pyproject.toml").write_text(
        '[build-system]\nrequires = ["uv_build == 0.13.8"]\n', encoding="utf-8"
    )
    assert any("disagree" in e for e in drift(tmp_path))


def test_member_without_a_backend_pin_fails(tmp_path: Path) -> None:
    write_repo(tmp_path, '["uv==0.13.9"]')
    (tmp_path / "core" / "pyproject.toml").write_text(
        '[build-system]\nrequires = ["hatchling"]\n', encoding="utf-8"
    )
    assert any("no uv_build pin" in e for e in drift(tmp_path))


def test_no_hook_pin_fails(tmp_path: Path) -> None:
    write_repo(tmp_path, '["pyyaml==6.0.3"]')
    (tmp_path / ".pre-commit-config.yaml").write_text(
        "repos:\n- repo: local\n  hooks:\n  - id: a\n    additional_dependencies: []\n",
        encoding="utf-8",
    )
    assert any("no hook pins uv" in e for e in drift(tmp_path))


def test_no_members_fails(tmp_path: Path) -> None:
    write_repo(tmp_path, '["uv==0.13.9"]')
    (tmp_path / "pyproject.toml").write_text(
        "[tool.uv.workspace]\nmembers = []\n", encoding="utf-8"
    )
    assert any("no workspace members" in e for e in drift(tmp_path))


def test_unpinned_backend_fails(tmp_path: Path) -> None:
    write_repo(tmp_path, '["uv==0.13.9"]')
    (tmp_path / "core" / "pyproject.toml").write_text(
        '[build-system]\nrequires = ["uv_build>=0.13"]\n', encoding="utf-8"
    )
    assert any("not an exact pin" in e for e in drift(tmp_path))
