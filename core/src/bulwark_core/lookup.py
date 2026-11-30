"""Find a game pack's adapter class by its game's name (decision 0003).

A pack declares its adapter class under the `bulwark.adapters` entry point group, with the game's
short name as the entry's name:

    [project.entry-points."bulwark.adapters"]
    mindustry = "bulwark_mindustry.adapter:MindustryAdapter"

`find_adapter("mindustry")` loads that class and returns it with the entry's name and the name and
version of the distribution that declared it. A recorded run takes its `game` and `pack` from that
result, so the run record names the code that really ran.

The lookup returns the class, not an adapter. How a pack's adapter is built is the pack's own
business, since each game connects in its own way. The architecture doc's "Finding and building an
adapter" has the rules.
"""

import importlib.metadata
from dataclasses import dataclass
from typing import Any

from bulwark_core.runs import Distribution

__all__ = [
    "ENTRY_POINT_GROUP",
    "AdapterClaimedTwiceError",
    "AdapterLookupError",
    "AdapterNotFoundError",
    "FoundAdapter",
    "find_adapter",
]

ENTRY_POINT_GROUP = "bulwark.adapters"
"""The entry point group every pack declares its adapter class under."""


class AdapterLookupError(LookupError):
    """The lookup could not settle on one adapter class for the game's name."""


class AdapterNotFoundError(AdapterLookupError):
    """No installed distribution declares an adapter under the game's name."""


class AdapterClaimedTwiceError(AdapterLookupError):
    """More than one installed entry declares an adapter under the game's name."""


@dataclass(frozen=True)
class FoundAdapter:
    """What the lookup found: the game's name, the pack's distribution and its adapter class.

    `game` is the entry point's name, which the run record holds as `game`. `pack` is the name and
    version of the distribution that declared it, which the run record holds as `pack`.
    """

    game: str
    pack: Distribution
    adapter_class: type[Any]


def _describe(entry: importlib.metadata.EntryPoint) -> str:
    dist = entry.dist
    owner = "an unknown distribution" if dist is None else f"{dist.name} {dist.version}"
    return f"{owner} ({entry.value})"


def find_adapter(game: str) -> FoundAdapter:
    """Load the adapter class installed under `game`, and say which distribution declared it.

    Raises AdapterNotFoundError, listing the names that are installed, when no entry has that
    name. Raises AdapterClaimedTwiceError, naming each claimant, when more than one has. Raises
    AdapterLookupError when the entry has no distribution, or loads something that is not a
    class. An entry whose module fails to import raises that module's own error.
    """
    if not isinstance(game, str) or not game:
        raise ValueError(f"game must be a non-empty name, got {game!r}")
    entries = importlib.metadata.entry_points(group=ENTRY_POINT_GROUP)
    matches = [entry for entry in entries if entry.name == game]
    if not matches:
        names = sorted({entry.name for entry in entries})
        installed = ", ".join(names) if names else "none"
        raise AdapterNotFoundError(
            f"no adapter is installed under the name {game!r}. Installed: {installed}"
        )
    if len(matches) > 1:
        claimants = " and ".join(_describe(entry) for entry in matches)
        raise AdapterClaimedTwiceError(
            f"more than one adapter is installed under the name {game!r}: {claimants}. "
            "Uninstall all but one"
        )
    entry = matches[0]
    dist = entry.dist
    if dist is None:
        raise AdapterLookupError(f"the entry {game!r} ({entry.value}) has no distribution")
    loaded = entry.load()
    if not isinstance(loaded, type):
        raise AdapterLookupError(
            f"the entry {game!r} ({entry.value}) must point at an adapter class, "
            f"got {type(loaded).__name__}"
        )
    return FoundAdapter(
        game=entry.name,
        pack=Distribution(dist.name, dist.version),
        adapter_class=loaded,
    )
