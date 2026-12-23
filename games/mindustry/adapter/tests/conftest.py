"""Fixtures for the integration tests, which start a real Mindustry server with the plugin.

The integration tests carry the `integration` mark and are left out of a plain pytest run, so the
hooks never start a server. Run them with the pinned JDK on PATH:

    mise exec -- uv run python -m pytest -m integration
"""

from __future__ import annotations

import contextlib
import os
import re
import shutil
import socket
import subprocess
import threading
import time
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from filelock import FileLock

from bulwark_mindustry import client, server
from bulwark_mindustry.client import BridgeClient

START_TIMEOUT_SECONDS = 180
"""Long enough for a first run, which downloads the server jar and builds the plugin."""

STOP_TIMEOUT_SECONDS = 30

ANSI_ESCAPE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
"""An ANSI escape sequence, such as a colour code. Arc's log wraps each `@` argument in colour
codes where the terminal allows them, as on Linux, and leaves them out on Windows."""


def plain(line: str) -> str:
    """Return a log line with its ANSI escape sequences taken out, so tests match its text the
    same way on every platform."""
    return ANSI_ESCAPE.sub("", line)


def pump_lines(stream: Iterable[str], log: list[str]) -> None:
    """Append each line of the server's output to `log`, as plain text, until the output ends."""
    for line in stream:
        log.append(plain(line))


BUILD_LOCK_NAME = "bulwark-plugin-build.lock"
"""The lock file's name. It sits in the plugin's build/ folder, which git ignores."""


def build_plugin_locked(java: str, plugin_dir: Path, dest_dir: Path) -> Path:
    """Build the plugin jar while holding a lock on the plugin folder, copy it into `dest_dir`
    before the lock is released, and return the copy's path.

    Gradle does not take kindly to two builds in one folder. Two test sessions started together
    take turns instead: the second waits for the first, then runs its own build, which Gradle
    finishes fast when no source changed. The copy keeps the jar name, which the server expects in
    its mods folder, and it belongs to this session alone, so another session's later build cannot
    rewrite the jar this one installs. A failed build raises server.LauncherError and releases the
    lock.
    """
    lock_path = plugin_dir / "build" / BUILD_LOCK_NAME
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(lock_path):
        built = server.build_plugin(java, plugin_dir)
        dest_dir.mkdir(parents=True, exist_ok=True)
        return Path(shutil.copyfile(built, dest_dir / built.name))


LISTENING = re.compile(re.escape(client.LISTENING_LINE) + r"(\S+):(\d+)")


@dataclass
class RunningServer:
    """A server started for the test session, and the port its bridge got."""

    process: subprocess.Popen[str]
    host: str
    port: int
    log: list[str] = field(default_factory=list)
    """The server's log lines so far, with their ANSI escape sequences taken out."""


MAX_PORT_TRIES = 50


def _claim(kind: int, port: int) -> socket.socket:
    """Bind a socket on all interfaces, as the server does, and return it.

    On Windows the socket is exclusive, so a port held on any one address counts as taken. Without
    that, Windows lets a bind on all interfaces sit beside a bind on one address.
    """
    sock = socket.socket(socket.AF_INET, kind)
    try:
        exclusive = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)
        if exclusive is not None:
            sock.setsockopt(socket.SOL_SOCKET, exclusive, 1)
        sock.bind(("", port))
    except OSError:
        sock.close()
        raise
    return sock


def free_game_port() -> int:
    """Return a port that is free for both TCP and UDP, which Mindustry's game port uses.

    The server opens its game port on all interfaces, so the check binds on all interfaces too: a
    port held on any address, by another test run or any other program, counts as taken.

    The OS picks a port for one protocol, and the helper checks the other. The tries take turns, TCP
    first. Windows hands out ports in order and can reserve a block of them for one protocol, so
    picks for the other protocol alone can all land in that block. The port is released before the
    server binds it, so a rare race remains, as with any pick-then-bind.
    """
    tcp, udp = ("TCP", socket.SOCK_STREAM), ("UDP", socket.SOCK_DGRAM)
    picked: list[str] = []
    last_error: OSError | None = None
    for attempt in range(MAX_PORT_TRIES):
        (name, kind), (_, other) = (tcp, udp) if attempt % 2 == 0 else (udp, tcp)
        try:
            with _claim(kind, 0) as held:
                port: int = held.getsockname()[1]
                picked.append(f"{name} {port}")
                _claim(other, port).close()
        except OSError as error:
            last_error = error
            continue
        return port
    raise OSError(
        f"no port free for both TCP and UDP after {MAX_PORT_TRIES} tries. "
        f"Ports the OS picked: {', '.join(picked) or 'none'}. Last error: {last_error}"
    )


def _wait_for_listening(process: subprocess.Popen[str], log: list[str]) -> tuple[str, int]:
    deadline = time.monotonic() + START_TIMEOUT_SECONDS
    seen = 0
    while time.monotonic() < deadline:
        # Read by index, so a line the pump thread appends mid-scan is never skipped.
        while seen < len(log):
            match = LISTENING.search(log[seen])
            seen += 1
            if match is not None:
                return match.group(1), int(match.group(2))
        if process.poll() is not None:
            break
        time.sleep(0.1)
    tail = "".join(log[-40:])
    pytest.fail(f"the server's bridge did not start. Last lines of its log:\n{tail}")


def _stop(process: subprocess.Popen[str]) -> None:
    if process.poll() is not None:
        return
    try:
        assert process.stdin is not None
        process.stdin.write("exit\n")
        process.stdin.flush()
        process.wait(STOP_TIMEOUT_SECONDS)
    except (OSError, subprocess.TimeoutExpired):
        process.kill()
        process.wait(STOP_TIMEOUT_SECONDS)


@contextlib.contextmanager
def start_server(plugin_jar: Path, server_dir: Path) -> Iterator[RunningServer]:
    """Start a server through the launcher, in `server_dir`, with the plugin jar the session built,
    on ports the OS picks, and stop it on exit.

    The bridge port is picked by the plugin. The game port is picked here and passed to the server,
    so two servers on one machine do not both open Mindustry's fixed 6567.
    """
    try:
        command = server.prepare(
            server_dir=server_dir, game_port=free_game_port(), plugin_jar=plugin_jar
        )
    except server.LauncherError as error:
        pytest.fail(f"the launcher could not prepare the server: {error}")
    env = dict(os.environ, **{client.PORT_VARIABLE: "0"})
    process = subprocess.Popen(  # noqa: S603
        command,
        cwd=server_dir,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    log: list[str] = []

    assert process.stdout is not None
    threading.Thread(
        target=pump_lines, args=(process.stdout, log), name="mindustry-log", daemon=True
    ).start()
    try:
        host, port = _wait_for_listening(process, log)
        yield RunningServer(process=process, host=host, port=port, log=log)
    finally:
        _stop(process)


@pytest.fixture(scope="session")
def plugin_jar(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The plugin jar, built once for the whole test session and shared by every server.

    It is a copy in a folder of the session's own, so a build in another session cannot rewrite it.
    """
    try:
        return build_plugin_locked(
            server.find_java(), server.PLUGIN_DIR, tmp_path_factory.mktemp("plugin")
        )
    except server.LauncherError as error:
        pytest.fail(f"the launcher could not build the plugin: {error}")


def new_server_folder(parent: Path) -> Path:
    """Make a folder of the test's own under `parent`, with its own copy of the server jar, and
    return it.

    The jar is fetched into the launcher's folder, if it is not there yet, and copied from there,
    so it is downloaded at most once. A server that runs in the new folder keeps its config, saves,
    logs and plugin jar there, so no other server, in this session or another, writes to them.
    """
    server_dir = parent / "server"
    server_dir.mkdir(parents=True)
    try:
        jar = server.ensure_server_jar(server.SERVER_DIR)
    except server.LauncherError as error:
        pytest.fail(f"the launcher could not get the server jar: {error}")
    shutil.copyfile(jar, server_dir / jar.name)
    return server_dir


@pytest.fixture(scope="session")
def mindustry_server(
    plugin_jar: Path, tmp_path_factory: pytest.TempPathFactory
) -> Iterator[RunningServer]:
    """One server for the whole test session, in a folder of the session's own.

    It does not use the launcher's `games/mindustry/server/` folder, so a second session started
    in the same checkout does not share its config, saves or plugin jar.
    """
    with start_server(plugin_jar, new_server_folder(tmp_path_factory.mktemp("session"))) as running:
        yield running


@pytest.fixture
def fresh_server(tmp_path: Path, plugin_jar: Path) -> Iterator[RunningServer]:
    """A server of the test's own, which has run nothing before the test.

    It runs in a folder of its own, so it does not overwrite the plugin jar or the settings of the
    session's server while that one runs.
    """
    with start_server(plugin_jar, new_server_folder(tmp_path)) as running:
        yield running


@pytest.fixture
def bridge(mindustry_server: RunningServer) -> Iterator[BridgeClient]:
    """A fresh connection to the session's server, closed after the test."""
    with BridgeClient.connect(mindustry_server.port) as connection:
        yield connection


@pytest.fixture
def fresh_map(bridge: BridgeClient) -> BridgeClient:
    """The test's bridge, on a fresh reset of the launcher's map at seed 0.

    Every test that steps takes this, so a game the test before it lost, or a wave timer a script
    turned off, never carries into it. A reset is server-wide, so it also serves a test that steps
    on a connection of its own.
    """
    bridge.reset(server.DEFAULT_MAP, 0)
    return bridge
