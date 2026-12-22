"""Replay a recorded run: send its logged actions again and check every observation matches.

Decision 0004's "Repeating a run" gives the same inputs: the record's map, seed and settings. A
replay goes one step further. It starts a fresh episode with those inputs, then sends the actions
the event log holds, in order, with the step counts it holds, and checks each call against the log:

- the settings `reset` resolves are the record's `settings.adapter`;
- every observation is the same bytes the log holds, at the same place;
- every `act` gives the results the log holds;
- the episode ends where the log's `end` says, with the same outcome.

It replays the log, not the agent, so it needs no agent and works for any pack. It refuses a log a
replay cannot repeat: a run that ended in an error, a log with no end, or an adapter that cannot
pause or does not report seeded runs as repeating, as measured. It stops at the first difference,
because the game state after it no longer follows the log.
"""

from dataclasses import dataclass
from pathlib import Path

from bulwark_core.adapter import ActionResult, Adapter, EpisodeEndedError, Outcome, Seeded
from bulwark_core.events import Entry, read_events
from bulwark_core.lookup import FoundAdapter
from bulwark_core.runs import Distribution, installed_core, read_run

__all__ = ["Mismatch", "Replay", "ReplayError", "replay_run"]


class ReplayError(ValueError):
    """The run cannot be replayed: its folder, its code or the adapter cannot repeat it."""


@dataclass(frozen=True)
class Mismatch:
    """Where a replay first differed from the log: the entry's `seq` and kind, and what differed.

    `seq` is None when the difference is in `reset`'s settings, before any entry.
    """

    seq: int | None
    kind: str
    detail: str


@dataclass(frozen=True)
class Replay:
    """What a replay found. `checked` counts the log entries it compared before it stopped."""

    run: str
    checked: int
    mismatch: Mismatch | None

    @property
    def matches(self) -> bool:
        """True when every entry matched, through the log's end."""
        return self.mismatch is None


def replay_run(
    adapter: Adapter, folder: Path, *, found: FoundAdapter, core: Distribution | None = None
) -> Replay:
    """Replay the run in `folder` through `adapter`, and return the first mismatch, if any.

    `found` and `core` say what is installed. `core` defaults to the installed `bulwark-core`,
    read when `replay_run` is called. As decision 0004 sets for a repeat, the record's
    game, pack and core must match them, and the adapter's type must be exactly the class found.
    Raises ReplayError, before `reset`, when they do not, or when the run cannot be replayed.
    """
    core = installed_core() if core is None else core
    record = read_run(folder)
    log = read_events(folder)
    if type(adapter) is not found.adapter_class:
        raise ReplayError(
            f"the adapter is a {type(adapter).__name__}, not the "
            f"{found.adapter_class.__name__} found for the game {found.game!r}"
        )
    if (record.game, record.pack, record.core) != (found.game, found.pack, core):
        raise ReplayError(
            f"run {record.run} was recorded with {record.game} {record.pack} and {record.core}, "
            f"and this checkout has {found.game} {found.pack} and {core}"
        )
    if not log.complete:
        raise ReplayError(f"run {record.run} has no end entry, so it cannot be replayed")
    if log.entries[-1].reason == "error":
        raise ReplayError(f"run {record.run} ended in an error, so it cannot be replayed")
    adapter_settings = record.settings.get("adapter")
    if not isinstance(adapter_settings, dict):
        raise ReplayError(f"run {record.run} has no settings.adapter object to reset with")
    capabilities = adapter.capabilities()
    if not capabilities.can_pause or capabilities.seeded is not Seeded.YES:
        raise ReplayError(
            "the adapter must pause and report seeded runs as repeating, so a replay can be "
            f"expected to match; it reports can_pause={capabilities.can_pause} and "
            f"seeded={capabilities.seeded.value}"
        )
    first = adapter.reset(record.map, record.seed, adapter_settings)
    if dict(first.settings) != adapter_settings:
        return Replay(
            record.run,
            0,
            Mismatch(None, "reset", f"reset resolved {dict(first.settings)!r}, not the record's"),
        )
    return _walk(adapter, record.run, log.entries, first.observation)


class _State:
    """What the replay has produced and not yet matched against the log."""

    def __init__(self, observation: bytes) -> None:
        self.observation: bytes | None = observation
        self.results: list[ActionResult] | None = None
        self.ended = False
        self.outcome: Outcome | None = None


def _walk(adapter: Adapter, run: str, entries: tuple[Entry, ...], first: bytes) -> Replay:
    state = _State(first)
    for checked, entry in enumerate(entries):
        problem = _check(adapter, state, entry)
        if problem is not None:
            return Replay(run, checked, Mismatch(entry.seq, entry.kind, problem))
    return Replay(run, len(entries), None)


def _check(adapter: Adapter, state: _State, entry: Entry) -> str | None:
    """Make the call `entry` logged, or compare what the last call gave. Return what differs."""
    if entry.kind == "reset":
        return None if entry.seq == 0 else "a reset after the first entry"
    if entry.kind == "observation":
        return _observation(state, entry.data)
    if entry.kind == "end" and entry.reason == "stopped":
        # A person can stop the run partway through a call, so the log may lack that call's
        # results or observation. A stopped end only checks that the episode is still running.
        return _end(state, entry)
    if state.observation is not None:
        return f"the replay gave an observation the log has none of, before {entry.kind}"
    if state.results is not None and entry.kind != "results":
        return f"act gave results the log has none of, before {entry.kind}"
    if entry.kind == "actions":
        if state.ended:
            return "the log sends actions after the replay's episode ended"
        try:
            state.results = adapter.act(list(entry.actions or ()))
        except EpisodeEndedError:
            state.ended = True
        return None
    if entry.kind == "results":
        logged = list(entry.results or ())
        if state.results != logged:
            return f"act gave {state.results!r}, and the log holds {logged!r}"
        state.results = None
        return None
    if entry.kind == "step":
        return _step(adapter, state, entry.count)
    return _end(state, entry)


def _observation(state: _State, logged: bytes | None) -> str | None:
    replayed = state.observation
    state.observation = None
    if replayed is None:
        return "the log holds an observation the replay did not give"
    if replayed != logged:
        return _difference(replayed, logged or b"")
    return None


def _difference(replayed: bytes, logged: bytes) -> str:
    at = next(
        (i for i, (a, b) in enumerate(zip(replayed, logged, strict=False)) if a != b),
        min(len(replayed), len(logged)),
    )
    return (
        f"the observation differs from byte {at}: the replay gave {len(replayed)} bytes and the "
        f"log holds {len(logged)}"
    )


def _step(adapter: Adapter, state: _State, count: int | None) -> str | None:
    if state.ended:
        return "the log steps after the replay's episode ended"
    try:
        result = adapter.step(count or 0)
        if result.ended:
            state.ended = True
            state.outcome = result.outcome
            state.observation = result.observation
        else:
            state.observation = adapter.observe()
    except EpisodeEndedError:
        state.ended = True
    return None


def _end(state: _State, entry: Entry) -> str | None:
    if entry.reason == "done":
        if not state.ended:
            return "the log's episode ended, and the replay's did not"
        if state.outcome is not entry.outcome:
            return f"the replay's outcome is {state.outcome}, and the log's is {entry.outcome}"
        return None
    if state.ended:
        return "the replay's episode ended, and the log's run was stopped"
    return None
