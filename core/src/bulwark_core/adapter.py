"""The adapter interface: the methods every game pack provides to the core.

A pack's adapter class fits `Adapter`. The core never reads inside an observation or an action.
Each is bytes in the pack's schema, as decision 0004 sets, and the core stores them and hands them
back. The architecture doc, "The adapter interface", explains each rule here.

One episode runs like this:

    caps = adapter.capabilities()
    first = adapter.reset(map, seed, settings)
    while True:
        observation = adapter.observe()
        results = adapter.act(actions)
        if adapter.step(count).ended:
            break

After a step that ended the episode, the caller calls only `capabilities` or `reset`.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import Any, Protocol

from bulwark_core.events import ActionResult

__all__ = [
    "ActionResult",
    "Adapter",
    "Capabilities",
    "EpisodeEndedError",
    "ResetResult",
    "Seeded",
    "StepResult",
]


class Seeded(StrEnum):
    """Whether the same map, seed, settings and actions give the same run.

    YES and NO are both results of a measurement. A pack that has not measured reports UNMEASURED,
    never YES. Only YES lets a caller expect a repeat.
    """

    YES = "yes"
    NO = "no"
    UNMEASURED = "unmeasured"


def _check_bool(value: object, label: str) -> None:
    if not isinstance(value, bool):
        raise TypeError(f"{label} must be True or False, got {value!r}")


@dataclass(frozen=True)
class Capabilities:
    """What the game supports, so the caller picks the right way to run it.

    `can_pause`: the game waits between calls, so a step runs its count and then holds, unless
    the episode ends first.
    `fixed_step`: every step is the same length of game time.
    `seeded`: whether a seeded run repeats, as measured.
    """

    can_pause: bool
    fixed_step: bool
    seeded: Seeded

    def __post_init__(self) -> None:
        _check_bool(self.can_pause, "can_pause")
        _check_bool(self.fixed_step, "fixed_step")
        if not isinstance(self.seeded, Seeded):
            raise TypeError(f"seeded must be a Seeded value, got {self.seeded!r}")


@dataclass(frozen=True)
class ResetResult:
    """What `reset` returns: the settings with every default filled in, and the first observation.

    The settings go into the run record as they are, so they must be a JSON object. The run
    record's writer checks their values. The result keeps a read-only copy of the settings it is
    given, so a later change to the pack's own mapping cannot change what the run records. The
    copy is shallow: a nested value is still the pack's.
    """

    settings: Mapping[str, Any]
    observation: bytes

    def __post_init__(self) -> None:
        if not isinstance(self.settings, Mapping):
            raise TypeError(f"settings must be a mapping, got {type(self.settings).__name__}")
        for name in self.settings:
            if not isinstance(name, str):
                raise TypeError(f"every setting name must be a string, got {name!r}")
        object.__setattr__(self, "settings", MappingProxyType(dict(self.settings)))
        if not isinstance(self.observation, bytes):
            raise TypeError(f"observation must be bytes, got {type(self.observation).__name__}")


@dataclass(frozen=True)
class StepResult:
    """What `step` returns. `ended` is True when the episode is over.

    An episode can end part way through a step, so some of the steps asked for may not have run.
    """

    ended: bool

    def __post_init__(self) -> None:
        _check_bool(self.ended, "ended")


class EpisodeEndedError(Exception):
    """The episode ended since the last step, so there is nothing of it to observe or act on.

    A game can end an episode between two calls, for example by loading another map by itself.
    The adapter raises this from `observe` or `act` rather than hand back another episode's data.
    """


class Adapter(Protocol):
    """The methods every game pack provides. A pack defines what one step is."""

    def capabilities(self) -> Capabilities:
        """Report what the game supports. It may be called at any time, before `reset` too."""
        ...

    def reset(self, map: str, seed: int, settings: Mapping[str, Any]) -> ResetResult:
        """Start a new episode from a map, a seed and settings, and return the first observation.

        The map's name and the settings are the pack's. The seed is from 0 to 2^53 - 1.
        """
        ...

    def observe(self) -> bytes:
        """Return the current observation, in the pack's schema. It runs no steps.

        Raises EpisodeEndedError if the episode has ended since the last step.
        """
        ...

    def act(self, actions: Sequence[bytes]) -> list[ActionResult]:
        """Send the actions in order, and return one result per action, in the same order.

        It runs no steps. An action the game turns down, or the pack cannot read, comes back
        refused, with the pack's reason when it has one. Raises EpisodeEndedError if the episode
        has ended since the last step.
        """
        ...

    def step(self, count: int) -> StepResult:
        """Advance the game by `count` steps, `count` 1 or more, then return.

        The episode can end before every step has run, such as when the game's map ends. The
        result then says the episode ended. It also says so when the episode ended since the
        last call. A pack with a limit per request splits a large count itself.
        """
        ...
