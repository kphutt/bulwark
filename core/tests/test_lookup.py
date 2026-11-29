"""Tests for the adapter lookup, against distributions installed for the test on sys.path.

Each test writes a distribution's metadata, its `entry_points.txt` and its adapter module into its
own temporary folder, and puts that folder first on sys.path. importlib.metadata then finds it
the way it finds a pack that uv installed. Module names carry the test's folder name, so no test
imports another test's module.
"""

import importlib.metadata
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest

from bulwark_core import lookup
from bulwark_core.adapter import (
    ActionResult,
    Capabilities,
    Outcome,
    ResetResult,
    Seeded,
    StepResult,
)
from bulwark_core.events import read_events
from bulwark_core.lookup import (
    ENTRY_POINT_GROUP,
    AdapterClaimedTwiceError,
    AdapterLookupError,
    AdapterNotFoundError,
    FoundAdapter,
    find_adapter,
)
from bulwark_core.loop import LoopSettings, Recording, run_episode
from bulwark_core.runs import Distribution, read_run
from bulwark_core.scoring import Direction, ScoreSpec

COMMIT = "0123456789abcdef0123456789abcdef01234567"
RUN = "20261129-120000-abc123"

ADAPTER_SOURCE = '''
from bulwark_core.adapter import Capabilities, Outcome, ResetResult, Seeded, StepResult


class TinyAdapter:
    """A game that ends, won, on its first step."""

    def capabilities(self):
        return Capabilities(can_pause=True, fixed_step=True, seeded=Seeded.YES)

    def reset(self, map, seed, settings):
        return ResetResult(settings={"size": 1}, observation=b"start")

    def observe(self):
        return b"start"

    def act(self, actions):
        return []

    def step(self, count):
        return StepResult(ended=True, observation=b"end", outcome=Outcome.WIN)


def not_a_class():
    return TinyAdapter()
'''


def install(
    folder: Path,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    version: str,
    entries: Mapping[str, str],
) -> str:
    """Install a distribution with these `bulwark.adapters` entries, and return its module name.

    Each entry's value may use `{module}`, which becomes the adapter module's name.
    """
    module = f"tiny_{folder.name.replace('-', '_')}"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{module}.py").write_text(ADAPTER_SOURCE, encoding="utf-8")
    info = folder / f"{name.replace('-', '_')}-{version}.dist-info"
    info.mkdir()
    (info / "METADATA").write_text(
        f"Metadata-Version: 2.4\nName: {name}\nVersion: {version}\n", encoding="utf-8"
    )
    lines = [f"[{ENTRY_POINT_GROUP}]"]
    lines += [f"{game} = {value.format(module=module)}" for game, value in entries.items()]
    (info / "entry_points.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    monkeypatch.syspath_prepend(str(folder))
    return module


def test_the_lookup_returns_the_entry_name_the_distribution_and_the_class(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = install(
        tmp_path / "one", monkeypatch, "bulwark-tiny", "2.3.4", {"tiny": "{module}:TinyAdapter"}
    )
    found = find_adapter("tiny")
    assert found.game == "tiny"
    assert found.pack == Distribution("bulwark-tiny", "2.3.4")
    assert found.adapter_class.__module__ == module
    assert found.adapter_class.__name__ == "TinyAdapter"


def test_the_lookup_matches_the_name_exactly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    install(
        tmp_path / "exact",
        monkeypatch,
        "bulwark-tiny",
        "1.0",
        {"tiny": "{module}:TinyAdapter", "tiny-two": "{module}:TinyAdapter"},
    )
    with pytest.raises(AdapterNotFoundError):
        find_adapter("Tiny")
    assert find_adapter("tiny-two").game == "tiny-two"


def test_no_match_stops_and_lists_the_installed_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    install(
        tmp_path / "list",
        monkeypatch,
        "bulwark-tiny",
        "1.0",
        {"zeta": "{module}:TinyAdapter", "alpha": "{module}:TinyAdapter"},
    )
    installed = sorted(
        {entry.name for entry in importlib.metadata.entry_points(group=ENTRY_POINT_GROUP)}
    )
    assert "alpha" in installed
    assert "zeta" in installed
    with pytest.raises(AdapterNotFoundError) as caught:
        find_adapter("missing")
    assert str(caught.value) == (
        f"no adapter is installed under the name 'missing'. Installed: {', '.join(installed)}"
    )


def test_no_match_with_no_adapter_installed_says_none(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        importlib.metadata, "entry_points", lambda **_: importlib.metadata.EntryPoints(())
    )
    with pytest.raises(AdapterNotFoundError) as caught:
        find_adapter("missing")
    assert str(caught.value) == "no adapter is installed under the name 'missing'. Installed: none"


def test_two_distributions_claiming_one_name_stop_and_name_both(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = install(
        tmp_path / "first", monkeypatch, "bulwark-tiny", "1.0", {"tiny": "{module}:TinyAdapter"}
    )
    second = install(
        tmp_path / "second", monkeypatch, "bulwark-other", "2.0", {"tiny": "{module}:TinyAdapter"}
    )
    with pytest.raises(AdapterClaimedTwiceError) as caught:
        find_adapter("tiny")
    message = str(caught.value)
    assert message.startswith("more than one adapter is installed under the name 'tiny': ")
    assert f"bulwark-tiny 1.0 ({first}:TinyAdapter)" in message
    assert f"bulwark-other 2.0 ({second}:TinyAdapter)" in message
    assert " and " in message
    assert message.endswith(". Uninstall all but one")


def test_a_claimed_name_is_refused_before_anything_is_imported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    install(tmp_path / "a", monkeypatch, "bulwark-a", "1.0", {"tiny": "no_such_module:Thing"})
    install(tmp_path / "b", monkeypatch, "bulwark-b", "1.0", {"tiny": "no_such_module:Thing"})
    with pytest.raises(AdapterClaimedTwiceError):
        find_adapter("tiny")


def test_both_lookup_failures_are_lookup_errors() -> None:
    assert issubclass(AdapterNotFoundError, AdapterLookupError)
    assert issubclass(AdapterClaimedTwiceError, AdapterLookupError)
    assert issubclass(AdapterLookupError, LookupError)


def test_an_entry_that_is_not_a_class_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = install(
        tmp_path / "func", monkeypatch, "bulwark-tiny", "1.0", {"tiny": "{module}:not_a_class"}
    )
    with pytest.raises(AdapterLookupError) as caught:
        find_adapter("tiny")
    assert str(caught.value) == (
        f"the entry 'tiny' ({module}:not_a_class) must point at an adapter class, got function"
    )


def test_an_entry_with_no_distribution_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    entry = importlib.metadata.EntryPoint("tiny", "somewhere:Thing", ENTRY_POINT_GROUP)
    monkeypatch.setattr(
        importlib.metadata, "entry_points", lambda **_: importlib.metadata.EntryPoints((entry,))
    )
    with pytest.raises(AdapterLookupError) as caught:
        find_adapter("tiny")
    assert str(caught.value) == "the entry 'tiny' (somewhere:Thing) has no distribution"


def test_two_claimants_with_no_distribution_are_named_as_unknown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entries = (
        importlib.metadata.EntryPoint("tiny", "first:Thing", ENTRY_POINT_GROUP),
        importlib.metadata.EntryPoint("tiny", "second:Thing", ENTRY_POINT_GROUP),
    )
    monkeypatch.setattr(
        importlib.metadata, "entry_points", lambda **_: importlib.metadata.EntryPoints(entries)
    )
    with pytest.raises(AdapterClaimedTwiceError) as caught:
        find_adapter("tiny")
    assert str(caught.value) == (
        "more than one adapter is installed under the name 'tiny': an unknown distribution "
        "(first:Thing) and an unknown distribution (second:Thing). Uninstall all but one"
    )


def test_an_entry_whose_module_does_not_import_raises_the_import_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    install(tmp_path / "gone", monkeypatch, "bulwark-tiny", "1.0", {"tiny": "no_such_module:X"})
    with pytest.raises(ModuleNotFoundError):
        find_adapter("tiny")


@pytest.mark.parametrize("game", ["", None, 3])
def test_the_lookup_refuses_a_name_that_is_not_a_non_empty_string(game: Any) -> None:
    with pytest.raises(ValueError, match="game must be a non-empty name"):
        find_adapter(game)


def test_the_group_is_the_one_decision_0003_sets() -> None:
    assert lookup.ENTRY_POINT_GROUP == "bulwark.adapters"


# ---- a recorded run through a looked-up adapter ----


class Ends:
    """A scorer with one score: 1 for the observation `end`, else 0."""

    def scores(self) -> Sequence[ScoreSpec]:
        return [ScoreSpec("ended", Direction.HIGHER)]

    def score(self, observation: bytes) -> Sequence[float]:
        return [1 if observation == b"end" else 0]


class Idle:
    def decide(self, observation: bytes) -> Sequence[bytes]:
        return []


def test_a_recorded_run_takes_its_game_and_pack_from_the_lookup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    install(
        tmp_path / "pack", monkeypatch, "bulwark-tiny", "2.3.4", {"tiny": "{module}:TinyAdapter"}
    )
    found = find_adapter("tiny")
    episode = run_episode(
        found.adapter_class(),
        Idle(),
        scorer=Ends(),
        map="room",
        seed=7,
        settings={},
        loop=LoopSettings(steps_per_decision=10),
        record=Recording(
            runs_dir=tmp_path / "runs",
            found=found,
            core=Distribution("bulwark-core", "0.1.0"),
            commit=COMMIT,
            diff=b"",
            run=RUN,
            clock=lambda: 0.0,
        ),
    )
    assert episode.folder is not None
    record = read_run(episode.folder)
    assert record.game == "tiny"
    assert record.pack == Distribution("bulwark-tiny", "2.3.4")
    log = read_events(episode.folder)
    assert log.complete
    assert log.entries[-1].outcome == Outcome.WIN


class Other:
    """An adapter of another class than the one the lookup found."""

    def capabilities(self) -> Capabilities:
        return Capabilities(can_pause=True, fixed_step=True, seeded=Seeded.YES)

    def reset(self, map: str, seed: int, settings: Mapping[str, Any]) -> ResetResult:
        raise AssertionError("the loop must refuse the adapter before reset")

    def observe(self) -> bytes:
        return b""

    def act(self, actions: Sequence[bytes]) -> list[ActionResult]:
        return []

    def step(self, count: int) -> StepResult:
        return StepResult(ended=True)


class Found:
    """The class a lookup found, standing in for a pack's adapter class."""


def test_a_recorded_run_refuses_an_adapter_the_lookup_did_not_find(tmp_path: Path) -> None:
    found = FoundAdapter("tiny", Distribution("bulwark-tiny", "1.0"), Found)
    with pytest.raises(ValueError) as caught:
        run_episode(
            Other(),
            Idle(),
            scorer=Ends(),
            map="room",
            seed=7,
            settings={},
            loop=LoopSettings(steps_per_decision=10),
            record=Recording(
                runs_dir=tmp_path / "runs",
                found=found,
                core=Distribution("bulwark-core", "0.1.0"),
                commit=COMMIT,
                diff=b"",
                run=RUN,
            ),
        )
    assert str(caught.value) == (
        "the adapter is a Other, not the Found found for the game 'tiny', so the run record "
        "would name the wrong code"
    )
    assert not (tmp_path / "runs").exists()


class Impostor(Found):
    """A subclass of the found class, which could run code the found pack does not have."""

    def capabilities(self) -> Capabilities:
        return Capabilities(can_pause=True, fixed_step=True, seeded=Seeded.YES)

    def reset(self, map: str, seed: int, settings: Mapping[str, Any]) -> ResetResult:
        raise AssertionError("the loop must refuse the adapter before reset")

    def observe(self) -> bytes:
        return b""

    def act(self, actions: Sequence[bytes]) -> list[ActionResult]:
        return []

    def step(self, count: int) -> StepResult:
        return StepResult(ended=True)


def test_a_recorded_run_refuses_a_subclass_of_the_found_class(tmp_path: Path) -> None:
    found = FoundAdapter("tiny", Distribution("bulwark-tiny", "1.0"), Found)
    with pytest.raises(ValueError) as caught:
        run_episode(
            Impostor(),
            Idle(),
            scorer=Ends(),
            map="room",
            seed=7,
            settings={},
            loop=LoopSettings(steps_per_decision=10),
            record=Recording(
                runs_dir=tmp_path / "runs",
                found=found,
                core=Distribution("bulwark-core", "0.1.0"),
                commit=COMMIT,
                diff=b"",
                run=RUN,
            ),
        )
    assert str(caught.value) == (
        "the adapter is a Impostor, not the Found found for the game 'tiny', so the run record "
        "would name the wrong code"
    )
    assert not (tmp_path / "runs").exists()
