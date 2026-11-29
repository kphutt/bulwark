"""The built-in maps the pack's test runs use.

Every map here ships inside the Mindustry server jar and is loaded by name, so no map file is
copied into this repo (see the license notes in the pack's README). The README's "Test maps" section
lists the same maps, and a test checks the two agree.
"""

from __future__ import annotations

from dataclasses import dataclass

from bulwark_mindustry.server import DEFAULT_MAP, DEFAULT_MODE


@dataclass(frozen=True)
class BuiltInMap:
    """A built-in map and the game mode a test run plays it in."""

    name: str
    """The map's plain name, as the plugin's `reset` takes it."""

    mode: str
    """A `reset` game mode."""


TEST_MAPS: tuple[BuiltInMap, ...] = (
    BuiltInMap(DEFAULT_MAP, DEFAULT_MODE),
    BuiltInMap("Maze", "survival"),
    BuiltInMap("Debris Field", "survival"),
)
"""The maps test runs use, in README order. All three play in survival mode, the only mode any of
the server's 18 built-in maps accepts, since none has a core of the wave team."""
