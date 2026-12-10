"""The uv the hooks install must equal the uv_build backend every workspace member pins.

uv bundles a build backend of its own version. When a member pins `uv_build` to any other
version, uv downloads that wheel from PyPI into every fresh build environment, and uv.lock does
not hash it. Dependabot bumps the `uv_build` pins but not the hooks' uv, so this test fails the
build when the two drift apart.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
HOOK_PIN = re.compile(r"additional_dependencies:\s*\[\s*\"uv==([^\"]+)\"\s*\]")
BACKEND_PIN = re.compile(r"^uv_build==(.+)$")


def hook_uv_versions(config_text: str) -> list[str]:
    """Return the uv version of every hook that pins one, in file order."""
    return HOOK_PIN.findall(config_text)


def backend_versions(pyproject_text: str) -> list[str]:
    """Return the version of every `uv_build==` pin in a pyproject's build-system requires."""
    requires = tomllib.loads(pyproject_text).get("build-system", {}).get("requires", [])
    return [m.group(1) for r in requires if (m := BACKEND_PIN.match(r))]


def all_versions(root: Path) -> tuple[list[str], dict[str, list[str]]]:
    """Return the hooks' uv versions and each member's uv_build versions, read under root."""
    hooks = hook_uv_versions((root / ".pre-commit-config.yaml").read_text(encoding="utf-8"))
    members = {  # the workspace members: core/ and games/<game>/<pack>/
        p.relative_to(root).as_posix(): backend_versions(p.read_text(encoding="utf-8"))
        for p in sorted([*root.glob("*/pyproject.toml"), *root.glob("games/*/*/pyproject.toml")])
    }
    return hooks, {k: v for k, v in members.items() if v}


BUILD = '[build-system]\nrequires = ["uv_build=={}"]'


def drift(root: Path) -> str | None:
    """Return a message when the pins under root disagree or are missing, else None."""
    hooks, members = all_versions(root)
    if not hooks or not members:
        return f"missing pins: hooks {hooks}, members {members}"
    if len({*hooks, *(v for vs in members.values() for v in vs)}) != 1:
        return f"uv pins disagree: hooks {sorted(set(hooks))}, members {members}"
    return None


def test_hooks_uv_matches_every_uv_build_pin() -> None:
    assert drift(REPO) is None, drift(REPO)


def test_mismatch_is_detected(tmp_path: Path) -> None:
    (tmp_path / ".pre-commit-config.yaml").write_text(
        'additional_dependencies: ["uv==0.13.9"]', encoding="utf-8"
    )
    (tmp_path / "core").mkdir()
    pyproject = tmp_path / "core" / "pyproject.toml"
    pyproject.write_text(BUILD.format("0.13.10"), encoding="utf-8")
    assert drift(tmp_path) is not None
    pyproject.write_text(BUILD.format("0.13.9"), encoding="utf-8")
    assert drift(tmp_path) is None
