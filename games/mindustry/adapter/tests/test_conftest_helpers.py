"""Unit tests for the waits in conftest.py and test_bridge_integration.py, which start no server."""

from __future__ import annotations

import pytest

from bulwark_mindustry import client, envelope

from . import conftest
from .test_bridge_integration import wait_for_a_step


class _Alive:
    def poll(self) -> None:
        return None


class _GrowsAfterTheFirstRead(list[str]):
    """A log that gets the listening line right after the scan first reads it, as the pump thread
    can append one while the fixture is mid-scan."""

    grown = False

    def __getitem__(self, index):  # type: ignore[no-untyped-def]
        item = super().__getitem__(index)
        if not self.grown:
            self.grown = True
            self.append(f"{client.LISTENING_LINE}127.0.0.1:5555\n")
        return item


def test_wait_for_listening_finds_a_line_that_arrives_while_it_scans(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A scan that copies the log and then notes its length skips the new line, and would wait for
    # it until the timeout, so a short timeout turns that bug into a quick failure.
    monkeypatch.setattr(conftest, "START_TIMEOUT_SECONDS", 2)
    log = _GrowsAfterTheFirstRead(["starting\n"])
    found = conftest._wait_for_listening(_Alive(), log)  # type: ignore[arg-type]
    assert found == ("127.0.0.1", 5555)


class _BridgeThatAnswers:
    """A stand-in bridge whose steps fail with the given codes in turn, then return a tick."""

    def __init__(self, codes: list[int]) -> None:
        self.codes = list(codes)

    def step(self, ticks: int) -> int:
        if self.codes:
            raise client.RemoteError(1, envelope.ErrorObject(self.codes.pop(0), "not ready", None))
        return ticks


def test_wait_for_a_step_waits_through_no_game_and_a_map_that_ends_under_it() -> None:
    bridge = _BridgeThatAnswers([client.NO_GAME, client.MAP_ENDED, client.NO_GAME])
    assert wait_for_a_step(bridge, 5) == 1  # type: ignore[arg-type]
    assert bridge.codes == []


def test_wait_for_a_step_does_not_hide_another_error() -> None:
    bridge = _BridgeThatAnswers([client.NO_GAME, -32602])
    with pytest.raises(AssertionError):
        wait_for_a_step(bridge, 5)  # type: ignore[arg-type]
