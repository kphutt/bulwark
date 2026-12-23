"""Unit tests of the helpers in conftest.py and test_bridge_integration.py. No server starts."""

from __future__ import annotations

import io
import shutil
import socket
from pathlib import Path

import pytest
from filelock import FileLock, Timeout

from bulwark_mindustry import client, envelope, server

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
        self.observed = 0

    def observe(self) -> None:
        self.observed += 1

    def step(self, ticks: int) -> client.StepReply:
        if self.codes:
            raise client.RemoteError(1, envelope.ErrorObject(self.codes.pop(0), "not ready", None))
        return client.StepReply(tick=ticks, game_over=False, winner=None)


def test_wait_for_a_step_waits_through_no_game_and_a_map_that_ends_under_it() -> None:
    bridge = _BridgeThatAnswers([client.NO_GAME, client.MAP_ENDED, client.NO_GAME])
    assert wait_for_a_step(bridge, 5) == 1  # type: ignore[arg-type]
    assert bridge.codes == []
    # It reads the new map's episode once, after the one map-ended error.
    assert bridge.observed == 1


def test_wait_for_a_step_does_not_hide_another_error() -> None:
    bridge = _BridgeThatAnswers([client.NO_GAME, -32602])
    with pytest.raises(AssertionError):
        wait_for_a_step(bridge, 5)  # type: ignore[arg-type]


def test_free_game_port_is_free_for_tcp_and_udp() -> None:
    port = conftest.free_game_port()
    assert 0 < port < 65536
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as tcp:
        tcp.bind(("127.0.0.1", port))
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
        udp.bind(("127.0.0.1", port))


def test_free_game_port_tries_again_when_the_udp_side_is_taken(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real_socket = socket.socket
    udp_binds: list[int] = []

    class _UdpTakenOnce(real_socket):  # type: ignore[misc, valid-type]
        def bind(self, address):  # type: ignore[no-untyped-def]
            if self.type == socket.SOCK_DGRAM:
                udp_binds.append(address[1])
                if len(udp_binds) == 1:
                    raise OSError("taken")
            super().bind(address)

    monkeypatch.setattr(socket, "socket", _UdpTakenOnce)
    port = conftest.free_game_port()
    assert len(udp_binds) > 1
    assert port != udp_binds[0]


def test_free_game_port_does_not_repeat_a_port_that_is_in_use() -> None:
    first = conftest.free_game_port()
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as held:
        held.bind(("127.0.0.1", first))
        assert conftest.free_game_port() != first


@pytest.mark.parametrize("kind", [socket.SOCK_STREAM, socket.SOCK_DGRAM], ids=["tcp", "udp"])
@pytest.mark.parametrize("address", ["0.0.0.0", "127.0.0.2"], ids=["all-interfaces", "other-ip"])  # noqa: S104
def test_free_game_port_skips_a_port_held_beyond_127_0_0_1(
    monkeypatch: pytest.MonkeyPatch, kind: socket.SocketKind, address: str
) -> None:
    # The server opens its game port on all interfaces, so a port held on another interface, or on
    # all of them, is taken. A check that binds only 127.0.0.1 misses it on Windows, where a bind
    # on one address overlaps a bind on another, and misses the other-interface case on Linux.
    real_socket = socket.socket
    with real_socket(socket.AF_INET, kind) as held:
        try:
            held.bind((address, 0))
        except OSError:
            # macOS gives its loopback only 127.0.0.1 until someone adds more.
            pytest.skip(f"this machine has no address {address}")
        taken = held.getsockname()[1]
        picks: list[int] = []

        class _PicksTheTakenPortFirst(real_socket):  # type: ignore[misc, valid-type]
            def bind(self, address):  # type: ignore[no-untyped-def]
                # The first TCP bind asks for any port. Pretend the OS answered with the taken one.
                if self.type == socket.SOCK_STREAM and address[1] == 0 and not picks:
                    picks.append(taken)
                    address = (address[0], taken)
                super().bind(address)

        monkeypatch.setattr(socket, "socket", _PicksTheTakenPortFirst)
        port = conftest.free_game_port()
    assert picks == [taken]
    assert port != taken


def test_free_game_port_binds_both_protocols_on_all_interfaces(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real_socket = socket.socket
    binds: list[tuple[int, str]] = []

    class _Recording(real_socket):  # type: ignore[misc, valid-type]
        def bind(self, address):  # type: ignore[no-untyped-def]
            binds.append((self.type, address[0]))
            super().bind(address)

    monkeypatch.setattr(socket, "socket", _Recording)
    conftest.free_game_port()
    # The last two, since a port with one side taken makes the helper pick again. A later pick can
    # start with either protocol.
    assert sorted(binds[-2:]) == [(socket.SOCK_STREAM, ""), (socket.SOCK_DGRAM, "")]
    assert {host for _, host in binds} == {""}


def test_free_game_port_gives_up_when_every_pick_is_taken(monkeypatch: pytest.MonkeyPatch) -> None:
    tries: list[int] = []

    def refuse(kind: int, port: int) -> socket.socket:
        tries.append(port)
        raise OSError("taken")

    monkeypatch.setattr(conftest, "_claim", refuse)
    with pytest.raises(OSError, match="no port free for both TCP and UDP"):
        conftest.free_game_port()
    assert tries == [0] * conftest.MAX_PORT_TRIES


class _HeldPort:
    """A stand-in for a socket bound to `port`."""

    def __init__(self, port: int) -> None:
        self.port = port

    def __enter__(self) -> _HeldPort:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def getsockname(self) -> tuple[str, int]:
        return ("0.0.0.0", self.port)  # noqa: S104

    def close(self) -> None:
        pass


@pytest.mark.parametrize("blocked", [socket.SOCK_STREAM, socket.SOCK_DGRAM], ids=["tcp", "udp"])
def test_free_game_port_gets_past_a_block_reserved_for_one_protocol(
    monkeypatch: pytest.MonkeyPatch, blocked: socket.SocketKind
) -> None:
    # Windows hands out ports in order, from a separate counter for each protocol, and can reserve
    # a block of ports for one protocol only. Its own picks for that protocol skip the block. The
    # other protocol's picks walk through it, one port at a time.
    block = range(50000, 50000 + 4 * conftest.MAX_PORT_TRIES)
    counters = {socket.SOCK_STREAM: block.start, socket.SOCK_DGRAM: block.start}
    counters[blocked] = 60000

    def claim(kind: socket.SocketKind, port: int) -> _HeldPort:
        if port == 0:
            port = counters[kind]
            counters[kind] += 1
        if kind == blocked and port in block:
            raise OSError("reserved")
        return _HeldPort(port)

    monkeypatch.setattr(conftest, "_claim", claim)
    assert conftest.free_game_port() not in block


def test_free_game_port_says_which_ports_it_tried_and_why_the_last_one_failed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    picks = iter([50001, 60001, 50002])

    def claim(kind: socket.SocketKind, port: int) -> _HeldPort:
        if port != 0:
            raise OSError(f"{port} is reserved")
        return _HeldPort(next(picks))

    monkeypatch.setattr(conftest, "_claim", claim)
    monkeypatch.setattr(conftest, "MAX_PORT_TRIES", 3)
    with pytest.raises(OSError, match="no port free for both TCP and UDP") as caught:
        conftest.free_game_port()
    assert str(caught.value) == (
        "no port free for both TCP and UDP after 3 tries. "
        "Ports the OS picked: TCP 50001, UDP 60001, TCP 50002. Last error: 50002 is reserved"
    )


def test_a_server_folder_is_the_tests_own_with_its_own_copy_of_the_server_jar(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    shared = tmp_path / "shared" / "server-v1.jar"
    shared.parent.mkdir()
    shared.write_bytes(b"server jar")
    monkeypatch.setattr(server, "ensure_server_jar", lambda server_dir: shared)
    first = conftest.new_server_folder(tmp_path / "one")
    second = conftest.new_server_folder(tmp_path / "two")
    assert first != second
    assert server.SERVER_DIR not in (first, *first.parents)
    assert first.parent == tmp_path / "one"
    assert (first / shared.name).read_bytes() == b"server jar"
    # A copy: a server that rewrites its own jar leaves the shared one alone.
    (first / shared.name).write_bytes(b"changed")
    assert shared.read_bytes() == b"server jar"
    assert (second / shared.name).read_bytes() == b"server jar"


def test_a_server_folder_reports_a_server_jar_it_cannot_get(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def refuse(server_dir: Path) -> Path:
        raise server.LauncherError("no jar")

    monkeypatch.setattr(server, "ensure_server_jar", refuse)
    with pytest.raises(pytest.fail.Exception, match="could not get the server jar: no jar"):
        conftest.new_server_folder(tmp_path)


def test_plain_takes_the_colour_codes_out_of_a_log_line() -> None:
    # A line as Arc logs it on Linux, where each @ argument is wrapped in colour codes.
    line = (
        "\x1b[1m\x1b[90m[2026-11-29 08:00:00] \x1b[0m\x1b[94m[I]\x1b[0m bulwark clock: game over,"
        " won by \x1b[1m\x1b[94mcrux\x1b[0m. The map stays until the next reset.\x1b[0m\n"
    )
    assert conftest.plain(line) == (
        "[2026-11-29 08:00:00] [I] bulwark clock: game over, won by crux."
        " The map stays until the next reset.\n"
    )


def test_plain_leaves_a_line_with_no_escape_codes_as_it_is() -> None:
    line = "[I] bulwark clock: game over, won by crux. [brackets] and @ stay.\n"
    assert conftest.plain(line) == line


def test_plain_takes_out_escape_codes_that_are_not_colours() -> None:
    assert conftest.plain("\x1b[2Kcleared\x1b[1;5Hmoved") == "clearedmoved"


def test_the_log_pump_stores_plain_lines() -> None:
    log: list[str] = []
    conftest.pump_lines(io.StringIO("\x1b[94m[I]\x1b[0m one\ntwo\n"), log)
    assert log == ["[I] one\n", "two\n"]


def test_the_plugin_build_holds_the_lock_while_it_runs_and_is_copied(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    lock_path = tmp_path / "plugin" / "build" / conftest.BUILD_LOCK_NAME
    built = tmp_path / "plugin" / "build" / "libs" / "bulwark-plugin.jar"
    held: dict[str, bool] = {}

    def is_locked() -> bool:
        # A second session would wait here, so a lock taken with no wait times out.
        try:
            FileLock(lock_path).acquire(timeout=0)
        except Timeout:
            return True
        return False

    def build(java: str, plugin_dir: Path) -> Path:
        held["building"] = is_locked()
        built.parent.mkdir(parents=True)
        built.write_bytes(b"first build")
        return built

    real_copy = shutil.copyfile

    def copy(source: Path, dest: Path) -> Path:
        held["copying"] = is_locked()
        return real_copy(source, dest)

    monkeypatch.setattr(server, "build_plugin", build)
    monkeypatch.setattr(shutil, "copyfile", copy)
    jar = conftest.build_plugin_locked("java", tmp_path / "plugin", tmp_path / "copy")
    assert held == {"building": True, "copying": True}
    assert jar == tmp_path / "copy" / "bulwark-plugin.jar"
    assert jar.read_bytes() == b"first build"
    # Another session's build rewrites the original. The returned jar must not change.
    built.write_bytes(b"second build")
    assert jar.read_bytes() == b"first build"


def test_a_failed_plugin_build_releases_the_lock(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def fail(java: str, plugin_dir: Path) -> Path:
        raise server.LauncherError("the plugin build failed with exit code 1")

    monkeypatch.setattr(server, "build_plugin", fail)
    with pytest.raises(server.LauncherError, match="build failed"):
        conftest.build_plugin_locked("java", tmp_path, tmp_path / "copy")
    with FileLock(tmp_path / "build" / conftest.BUILD_LOCK_NAME).acquire(timeout=0):
        pass
