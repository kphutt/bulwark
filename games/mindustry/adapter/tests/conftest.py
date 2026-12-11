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


LISTENING = re.compile(re.escape(client.LISTENING_LINE) + r"(\S+):(\d+)")


@dataclass
class RunningServer:
    """A server started for the test session, and the port its bridge got."""

    process: subprocess.Popen[str]
    host: str
    port: int
    log: list[str] = field(default_factory=list)
    """The server's log lines so far, with their ANSI escape sequences taken out."""


def free_game_port() -> int:
    """Return a port that is free for both TCP and UDP, which Mindustry's game port uses.

    The OS picks a TCP port, and the helper checks the same UDP port is free too. The port is
    released before the server binds it, so a rare race remains, as with any pick-then-bind.
    """
    while True:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as tcp:
            tcp.bind(("127.0.0.1", 0))
            port: int = tcp.getsockname()[1]
            try:
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
                    udp.bind(("127.0.0.1", port))
            except OSError:
                continue
            return port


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
def start_server(server_dir: Path = server.SERVER_DIR) -> Iterator[RunningServer]:
    """Start a server through the launcher, in `server_dir`, on ports the OS picks, and stop it on
    exit.

    The bridge port is picked by the plugin. The game port is picked here and passed to the server,
    so two servers on one machine do not both open Mindustry's fixed 6567.
    """
    try:
        command = server.prepare(server_dir=server_dir, game_port=free_game_port())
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
def mindustry_server() -> Iterator[RunningServer]:
    """One server for the whole test session."""
    with start_server() as running:
        yield running


@pytest.fixture
def fresh_server(tmp_path: Path) -> Iterator[RunningServer]:
    """A server of the test's own, which has run nothing before the test.

    It runs in a folder of its own, so it does not overwrite the plugin jar or the settings of the
    session's server while that one runs. The server jar is fetched into the launcher's folder, if
    it is not there yet, and copied from there, so it is downloaded at most once.
    """
    server_dir = tmp_path / "server"
    server_dir.mkdir()
    try:
        jar = server.ensure_server_jar(server.SERVER_DIR)
    except server.LauncherError as error:
        pytest.fail(f"the launcher could not get the server jar: {error}")
    shutil.copyfile(jar, server_dir / jar.name)
    with start_server(server_dir) as running:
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
