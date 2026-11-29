"""The test-map list and the README's Test maps section name the same maps and modes."""

from __future__ import annotations

import re
from pathlib import Path

from bulwark_mindustry import maps, server

README = server.PACK_DIR / "README.md"
KNOWN_MODES = {"survival", "attack", "sandbox"}


def readme_rows(readme: Path) -> list[tuple[str, str]]:
    """The (map, mode) rows of the README's Test maps table, in order."""
    text = readme.read_text(encoding="utf-8")
    section = re.search(r"^## Test maps\n(.*?)(?=^## )", text, re.DOTALL | re.MULTILINE)
    assert section is not None, "the README has no Test maps section"
    rows = re.findall(r"^\| ([^|]+?) \| ([^|]+?) \|", section.group(1), re.MULTILINE)
    return [(name, mode) for name, mode in rows if name not in {"Map", "---"} and "---" not in name]


def test_the_readme_table_matches_the_constant() -> None:
    assert readme_rows(README) == [(m.name, m.mode) for m in maps.TEST_MAPS]


def test_the_launchers_default_map_is_a_test_map() -> None:
    assert server.DEFAULT_MAP in [m.name for m in maps.TEST_MAPS]


def test_names_are_unique_and_modes_are_known() -> None:
    names = [m.name for m in maps.TEST_MAPS]
    assert len(names) == len(set(names))
    assert {m.mode for m in maps.TEST_MAPS} <= KNOWN_MODES


def test_the_readme_check_reads_a_changed_table(tmp_path: Path) -> None:
    readme = tmp_path / "README.md"
    readme.write_text(
        "## Test maps\n\n| Map | Game mode | Why |\n|---|---|---|\n"
        "| A B | sandbox | x |\n\n## Next\n",
        encoding="utf-8",
    )
    assert readme_rows(readme) == [("A B", "sandbox")]
