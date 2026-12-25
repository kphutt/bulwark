"""Integration tests: the adapter's client against the real plugin on a real Mindustry server.

They are marked `integration`, so a plain pytest run and the hooks leave them out. See conftest.py
for the command that runs them.
"""

from __future__ import annotations

import contextlib
import json
import re
import socket
import struct
import threading
import time

import pytest

from bulwark_mindustry import client, envelope, framing, server
from bulwark_mindustry.adapter import STEP_READ_TIMEOUT_SECONDS
from bulwark_mindustry.client import BridgeClient
from bulwark_mindustry.envelope import Reply

from .conftest import RunningServer

pytestmark = pytest.mark.integration


def hello_body(request_id: int) -> bytes:
    return envelope.encode_request(request_id, "hello")


def assert_hello(reply: Reply, request_id: int) -> None:
    assert reply.id == request_id
    assert reply.error is None
    assert reply.result == {
        "protocol_version": envelope.PROTOCOL_VERSION,
        "mindustry_version": server.MINDUSTRY_VERSION.removeprefix("v"),
    }


def assert_error(reply: Reply, request_id: int | None, code: int) -> None:
    assert reply.id == request_id
    assert reply.error is not None, reply
    assert reply.error.code == code, reply.error
    assert reply.error.message


def assert_closed(bridge: BridgeClient) -> None:
    with pytest.raises((client.ConnectionClosedError, ConnectionResetError)):
        bridge.read_reply()


def test_hello_returns_both_versions(bridge: BridgeClient) -> None:
    hello = bridge.hello()
    assert hello.protocol_version == envelope.PROTOCOL_VERSION
    assert hello.mindustry_version == server.MINDUSTRY_VERSION.removeprefix("v")


def test_the_bridge_listens_on_loopback(mindustry_server: RunningServer) -> None:
    assert mindustry_server.host == "127.0.0.1"


def _non_loopback_address() -> str | None:
    """This machine's address on its default route, or None if it has none."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            # Connecting a UDP socket only picks a route. It sends nothing.
            probe.connect(("192.0.2.1", 9))
        except OSError:
            return None
        address: str = probe.getsockname()[0]
    return None if address.startswith("127.") or address == "0.0.0.0" else address  # noqa: S104


def test_the_plugin_accepts_no_connection_on_a_non_loopback_address(
    mindustry_server: RunningServer,
) -> None:
    address = _non_loopback_address()
    if address is None:
        pytest.skip("this machine has no non-loopback IPv4 address to try")
    # Refused or timed out: either way, the plugin did not accept it.
    with pytest.raises(OSError):
        socket.create_connection((address, mindustry_server.port), timeout=3).close()
    # The loopback address still works on the same port.
    with BridgeClient.connect(mindustry_server.port) as bridge:
        assert bridge.hello().protocol_version == envelope.PROTOCOL_VERSION


@pytest.mark.parametrize(
    "bad_body",
    [
        b"{not json",
        b"\xff\xfe",
        b"\xef\xbb\xbf{}",
        b'{"jsonrpc":"2.0","id":0,"method":"hello",}',
        b"{'jsonrpc':'2.0'}",
        b"NaN",
        b"01",
        b"[1,]",
        b'"tab\there"',
        b'"\\x"',
        b'"\\u12g4"',
        b"{} {}",
        b"/* comment */ {}",
        b'{"id":0,"id":1}',
        b"[" * 600 + b"]" * 600,
    ],
)
def test_a_malformed_body_between_two_requests_gets_its_reply_in_order(
    bridge: BridgeClient, bad_body: bytes
) -> None:
    bridge.send_request("hello")
    bridge.send_body(bad_body)
    bridge.send_request("hello")
    assert_hello(bridge.read_reply(), 0)
    assert_error(bridge.read_reply(), None, envelope.PARSE_ERROR)
    assert_hello(bridge.read_reply(), 1)


@pytest.mark.parametrize(
    ("body", "reply_id"),
    [
        (b"[]", None),
        (b"[{}]", None),
        (b"7", None),
        (b"null", None),
        (b'{"jsonrpc":"2.0","method":"hello"}', None),
        (b'{"jsonrpc":"2.0","id":"1","method":"hello"}', None),
        (b'{"jsonrpc":"2.0","id":-1,"method":"hello"}', None),
        (b'{"jsonrpc":"2.0","id":1.0,"method":"hello"}', None),
        (b'{"jsonrpc":"2.0","id":2147483648,"method":"hello"}', None),
        (b'{"jsonrpc":"2.0","id":5,"method":"hello","extra":1}', 5),
        (b'{"jsonrpc":"1.0","id":5,"method":"hello"}', 5),
        (b'{"id":5,"method":"hello"}', 5),
        (b'{"jsonrpc":"2.0","id":5}', 5),
        (b'{"jsonrpc":"2.0","id":5,"method":7}', 5),
        (b'{"jsonrpc":"2.0","id":5,"method":"hello","params":[]}', 5),
        (b'{"jsonrpc":"2.0","id":5,"method":"hello","params":null}', 5),
    ],
)
def test_an_invalid_request_gets_an_invalid_request_reply(
    bridge: BridgeClient, body: bytes, reply_id: int | None
) -> None:
    bridge.send_body(body)
    bridge.send_body(hello_body(9))
    assert_error(bridge.read_reply(), reply_id, envelope.INVALID_REQUEST)
    assert_hello(bridge.read_reply(), 9)


def test_the_largest_id_is_accepted(bridge: BridgeClient) -> None:
    bridge.send_body(hello_body(envelope.MAX_ID))
    assert_hello(bridge.read_reply(), envelope.MAX_ID)


def test_an_unknown_method_gets_method_not_found(bridge: BridgeClient) -> None:
    with pytest.raises(client.RemoteError) as caught:
        bridge.call("no_such_message")
    assert caught.value.code == envelope.METHOD_NOT_FOUND
    assert caught.value.request_id == 0


def test_an_error_message_repeats_only_the_start_of_a_long_name(bridge: BridgeClient) -> None:
    long_name = "m" * (framing.MAX_BODY_BYTES - 100)
    with pytest.raises(client.RemoteError) as caught:
        bridge.call(long_name)
    assert caught.value.code == envelope.METHOD_NOT_FOUND
    assert len(str(caught.value)) < 200


def test_hello_refuses_params(bridge: BridgeClient) -> None:
    with pytest.raises(client.RemoteError) as caught:
        bridge.call("hello", {"x": 1})
    assert caught.value.code == envelope.INVALID_PARAMS
    # An empty params object is the same as none.
    assert bridge.call("hello", {})["protocol_version"] == envelope.PROTOCOL_VERSION


def test_many_pipelined_requests_come_back_in_order(bridge: BridgeClient) -> None:
    ids = [bridge.send_request("hello") for _ in range(200)]
    for request_id in ids:
        assert_hello(bridge.read_reply(), request_id)


def test_a_body_at_the_size_limit_is_read_in_full(bridge: BridgeClient) -> None:
    # A hello whose params pad the body to exactly the largest size. hello refuses the params,
    # which proves the plugin read the whole body and parsed it.
    shell = json.dumps({"jsonrpc": "2.0", "id": 0, "method": "hello", "params": {"pad": ""}})
    pad = "x" * (framing.MAX_BODY_BYTES - len(shell))
    body = shell.replace('"pad": ""', f'"pad": "{pad}"').encode()
    assert len(body) == framing.MAX_BODY_BYTES
    bridge.send_body(body)
    bridge.send_body(hello_body(1))
    assert_error(bridge.read_reply(), 0, envelope.INVALID_PARAMS)
    assert_hello(bridge.read_reply(), 1)


@pytest.mark.parametrize("size", [0, -1, framing.MAX_BODY_BYTES + 1, -(2**31)])
def test_a_bad_prefix_gets_earlier_replies_then_an_error_then_a_close(
    bridge: BridgeClient, size: int
) -> None:
    bridge.send_body(hello_body(0))
    bridge.send_body(hello_body(1))
    bridge.send_raw(struct.pack(">i", size) + b"anything after it is never read")
    assert_hello(bridge.read_reply(), 0)
    assert_hello(bridge.read_reply(), 1)
    assert_error(bridge.read_reply(), None, envelope.INVALID_REQUEST)
    assert_closed(bridge)


def test_earlier_replies_survive_a_bad_prefix_with_much_unread_data_after_it(
    bridge: BridgeClient,
) -> None:
    # The plugin stops reading at the bad prefix, so most of these bytes are never read. Closing a
    # socket with unread input can reset the connection and drop replies not yet delivered.
    bridge.send_body(hello_body(0))
    bridge.send_body(hello_body(1))

    def send_the_rest() -> None:
        # The plugin may close before every byte has gone out, which breaks the send. That is
        # allowed. What matters is that the replies below still arrive.
        with contextlib.suppress(BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            bridge.send_raw(struct.pack(">i", 0) + b"x" * (4 * 1024 * 1024))

    # Send from a thread, so the plugin's close can come while the send is still going. Then wait
    # a second before reading, so a reset, if one comes, has arrived while the replies sit unread.
    #
    # Only a Windows run can catch a regression here. Without the plugin's drain, the close resets
    # the connection, and Windows throws away the replies the client has received but not yet
    # read. Linux keeps them and hands them over before it reports the reset, so on Linux this
    # test passes with or without the drain. With the wait, a Windows run fails every time if the
    # drain is gone.
    sender = threading.Thread(target=send_the_rest, name="unread-data-sender")
    sender.start()
    time.sleep(1)
    try:
        assert_hello(bridge.read_reply(), 0)
        assert_hello(bridge.read_reply(), 1)
        assert_error(bridge.read_reply(), None, envelope.INVALID_REQUEST)
        assert_closed(bridge)
    finally:
        sender.join(timeout=30)
    assert not sender.is_alive()


def test_a_drain_ends_after_its_time_limit(bridge: BridgeClient) -> None:
    # A client that keeps its socket open after a framing error must not hold the connection
    # forever. The plugin drops what the client sends for at most 5 seconds, then closes.
    bridge.send_raw(struct.pack(">i", 0))
    assert_error(bridge.read_reply(), None, envelope.INVALID_REQUEST)
    assert_closed(bridge)  # the plugin's end of stream, from its shutdownOutput
    start = time.monotonic()
    closed_after = None
    while time.monotonic() - start < 12:
        try:
            # The plugin still reads and drops these until the limit. Once it has closed, a send
            # fails with a reset.
            bridge.send_raw(b"y" * 1024)
        except OSError:
            closed_after = time.monotonic() - start
            break
        time.sleep(0.05)
    assert closed_after is not None, "the plugin never closed the drained connection"
    assert 4.0 < closed_after < 7.5


def test_a_partial_frame_then_a_close_leaves_the_bridge_working(
    mindustry_server: RunningServer,
) -> None:
    with BridgeClient.connect(mindustry_server.port) as first:
        first.send_raw(b"\x00\x00\x00\x10only part")
    with BridgeClient.connect(mindustry_server.port) as second:
        assert second.hello().protocol_version == envelope.PROTOCOL_VERSION


def test_replies_still_come_after_the_client_ends_its_stream(bridge: BridgeClient) -> None:
    bridge.send_body(hello_body(0))
    bridge.send_body(hello_body(1))
    bridge._sock.shutdown(socket.SHUT_WR)
    assert_hello(bridge.read_reply(), 0)
    assert_hello(bridge.read_reply(), 1)
    assert_closed(bridge)


def test_two_connections_each_get_their_own_replies(mindustry_server: RunningServer) -> None:
    with (
        BridgeClient.connect(mindustry_server.port) as first,
        BridgeClient.connect(mindustry_server.port) as second,
    ):
        first.send_request("hello")
        second.send_request("no_such_message")
        first.send_request("hello")
        assert_error(second.read_reply(), 0, envelope.METHOD_NOT_FOUND)
        assert_hello(first.read_reply(), 0)
        assert_hello(first.read_reply(), 1)


# ---- step ----


def console(mindustry_server: RunningServer, command: str) -> None:
    """Type a command into the server's console."""
    stdin = mindustry_server.process.stdin
    assert stdin is not None
    stdin.write(command + "\n")
    stdin.flush()


@pytest.mark.usefixtures("fresh_map")
def test_two_steps_of_120_ticks_are_exactly_120_ticks_apart(bridge: BridgeClient) -> None:
    first = bridge.step(120).tick
    second = bridge.step(120).tick
    assert second - first == 120


@pytest.mark.usefixtures("fresh_map")
def test_no_tick_runs_without_a_step(bridge: BridgeClient) -> None:
    # A step of 1 on each side of the wait: if the game ran at all while it waited, the two ticks
    # would be more than 1 apart.
    before = bridge.step(1).tick
    time.sleep(1)
    after = bridge.step(1).tick
    assert after - before == 1


@pytest.mark.usefixtures("fresh_map")
def test_steps_run_faster_than_the_frame_wait_allows(bridge: BridgeClient) -> None:
    # With the server's wait between frames, 1,200 ticks take 20 seconds. Each tick is still
    # exactly 1/60 s of game time, so the tick moves by exactly 1,200.
    before = bridge.step(1).tick
    start = time.monotonic()
    after = bridge.step(1200).tick
    elapsed = time.monotonic() - start
    assert after - before == 1200
    assert elapsed < 10, f"1,200 ticks took {elapsed:.1f} s"


@pytest.mark.parametrize(
    ("params", "reason"),
    [
        ({"ticks": 0}, "ticks must be at least 1, got 0."),
        ({"ticks": -1}, "ticks must be at least 1, got -1."),
        ({"ticks": -(10**20)}, "ticks must be at least 1, got -100000000000000000000."),
        (
            {"ticks": client.MAX_STEP_TICKS + 1},
            f"ticks must be at most {client.MAX_STEP_TICKS}, got {client.MAX_STEP_TICKS + 1}.",
        ),
        (
            {"ticks": 10**20},
            f"ticks must be at most {client.MAX_STEP_TICKS}, got 100000000000000000000.",
        ),
        ({"ticks": 1.0}, "ticks must be an integer."),
        ({"ticks": 1e2}, "ticks must be an integer."),
        ({"ticks": True}, "ticks must be an integer."),
        ({"ticks": "120"}, "ticks must be an integer."),
        ({"ticks": None}, "ticks must be an integer."),
        ({}, "step needs ticks and episode params."),
        (None, "step needs ticks and episode params."),
        ({"ticks": 1, "extra": 1}, 'step has an unknown param "extra".'),
    ],
)
@pytest.mark.usefixtures("fresh_map")
def test_step_refuses_a_bad_count_with_a_reason(
    bridge: BridgeClient, params: dict[str, object] | None, reason: str
) -> None:
    before = bridge.step(1).tick
    if params and "ticks" in params:
        params = {**params, "episode": bridge.episode}
    with pytest.raises(client.RemoteError) as caught:
        bridge.call("step", params)
    assert caught.value.code == envelope.INVALID_PARAMS
    assert str(caught.value) == f"{reason} (code {envelope.INVALID_PARAMS})"
    # A refused step runs no ticks.
    assert bridge.step(1).tick - before == 1


@pytest.mark.parametrize(
    ("params", "reason"),
    [
        ({"ticks": 1}, "step needs an episode param."),
        ({"episode": 1}, "step needs a ticks param."),
        ({"ticks": 1, "episode": None}, "episode must be an integer."),
        ({"ticks": 1, "episode": "1"}, "episode must be an integer."),
        ({"ticks": 1, "episode": True}, "episode must be an integer."),
        ({"ticks": 1, "episode": 1.0}, "episode must be an integer."),
        ({"ticks": 1, "episode": 1e2}, "episode must be an integer."),
        ({"ticks": 1, "episode": -1}, "episode must be at least 0, got -1."),
        (
            {"ticks": 1, "episode": 2**31},
            "episode must be at most 2147483647, got 2147483648.",
        ),
    ],
)
@pytest.mark.usefixtures("fresh_map")
def test_step_refuses_a_missing_or_bad_episode_with_a_reason(
    bridge: BridgeClient, params: dict[str, object], reason: str
) -> None:
    before = bridge.observe().tick
    with pytest.raises(client.RemoteError) as caught:
        bridge.call("step", params)
    assert caught.value.code == envelope.INVALID_PARAMS
    assert str(caught.value) == f"{reason} (code {envelope.INVALID_PARAMS})"
    # A refused step runs no ticks.
    assert bridge.observe().tick == before


@pytest.mark.usefixtures("fresh_map")
def test_step_for_another_episode_is_refused_and_runs_no_tick(bridge: BridgeClient) -> None:
    before = bridge.observe()
    assert before.episode is not None
    with pytest.raises(client.RemoteError) as caught:
        bridge.step(5, episode=before.episode + 1)
    assert caught.value.code == client.MAP_ENDED
    assert f"episode {before.episode + 1}" in str(caught.value)
    assert bridge.observe().tick == before.tick


def test_a_step_with_no_map_gets_no_game_before_the_episode_is_checked(
    mindustry_server: RunningServer, bridge: BridgeClient
) -> None:
    bridge.reset(server.DEFAULT_MAP, 0)
    console(mindustry_server, "stop")
    wait_for_no_game(bridge)
    with pytest.raises(client.RemoteError) as caught:
        bridge.step(1, episode=0)
    assert caught.value.code == client.NO_GAME
    host_again(mindustry_server, bridge)


@pytest.mark.usefixtures("fresh_map")
def test_a_step_holds_requests_on_other_connections_until_it_ends(
    mindustry_server: RunningServer,
) -> None:
    # 20,000 ticks take about half a second on an ordinary machine, so the second request is sent
    # while the step still runs. It waits for the step to end, so its one tick comes after them.
    # By then waves 1 and 2 have walked to the undefended core, and it falls soon after. The map
    # is left that way, because the fresh_map fixture gives each test that steps a new map.
    ticks = 20_000
    with (
        BridgeClient.connect(mindustry_server.port, timeout=STEP_READ_TIMEOUT_SECONDS) as first,
        BridgeClient.connect(mindustry_server.port, timeout=STEP_READ_TIMEOUT_SECONDS) as second,
    ):
        first.observe()
        second.observe()
        before = first.step(1).tick
        first.send_request("step", {"ticks": ticks, "episode": first.episode})
        time.sleep(0.05)
        after = second.step(1).tick
        reply = first.read_reply()
        assert reply.error is None, reply
        assert client.parse_step_result(reply.result).tick == before + ticks
        assert after == before + ticks + 1


@pytest.mark.usefixtures("fresh_map")
def test_a_request_queued_behind_a_step_waits_for_it(bridge: BridgeClient) -> None:
    # Both frames go out in one write, so the plugin queues them together and meets the second
    # in the same update that starts the first. The second must still wait for the first to end.
    before = bridge.step(1).tick
    frames = framing.encode_frame(
        envelope.encode_request(100, "step", {"ticks": 1000, "episode": bridge.episode})
    )
    frames += framing.encode_frame(
        envelope.encode_request(101, "step", {"ticks": 1, "episode": bridge.episode})
    )
    bridge.send_raw(frames)
    first = bridge.read_reply()
    second = bridge.read_reply()
    assert (first.id, first.error, second.id, second.error) == (100, None, 101, None)
    assert client.parse_step_result(first.result).tick == before + 1000
    assert client.parse_step_result(second.result).tick == before + 1001


@pytest.mark.usefixtures("fresh_map")
def test_steps_still_run_with_auto_pause_on(
    mindustry_server: RunningServer, bridge: BridgeClient
) -> None:
    # With autoPause on and no player online, ServerControl pauses the game in every frame, from
    # a Trigger.update handler that runs inside Logic.update. Only the clock's own Trigger.update
    # hold sets playing again before Logic.update checks the pause.
    console(mindustry_server, "config autoPause true")
    try:
        # The console reads commands on its own thread, so give it a moment to apply the setting.
        time.sleep(0.5)
        first = bridge.step(1).tick
        second = bridge.step(120).tick
        assert second - first == 120
    finally:
        console(mindustry_server, "config autoPause false")
        time.sleep(0.5)


def wait_for_no_game(bridge: BridgeClient) -> None:
    """Step until the plugin answers no game, as it does once the map has stopped.

    The step is for episode 0, which no map has, so it runs no tick: with a map loaded, it gets
    the map-ended error.
    """
    deadline = time.monotonic() + 30
    while True:
        try:
            bridge.step(1, episode=0)
        except client.RemoteError as error:
            # A map that is still loaded refuses the step for episode 0, and a map that ends under
            # a step ends it with the same error. The next step sees no map.
            if error.code != client.MAP_ENDED:
                assert error.code == client.NO_GAME
                assert "No map is loaded" in str(error)
                return
        assert time.monotonic() < deadline, "the server never stopped its map"
        time.sleep(0.1)


def read_the_episode(bridge: BridgeClient) -> None:
    """Observe, so the next step is for the loaded map. With no map, nothing is read."""
    try:
        bridge.observe()
    except client.RemoteError as error:
        assert error.code == client.NO_GAME, error


def wait_for_a_step(bridge: BridgeClient, wait_seconds: float = 60) -> int:
    """Step 1 tick, again and again, until a map is loaded and the step runs on it. Return its tick.

    While a map loads, the game already counts as running, so a step can start and then see the
    load's reset end the map under it (the map-ended error). Before the map exists, a step finds no
    map (the no-game error). Both mean the map is not ready yet, so both are waited through. A new
    map has a new episode, so after a map-ended error the bridge observes, to step for that map.
    """
    deadline = time.monotonic() + wait_seconds
    while True:
        try:
            return bridge.step(1).tick
        except ValueError:
            # A bridge that has read no map yet has no episode to step for.
            read_the_episode(bridge)
        except client.RemoteError as error:
            assert error.code in (client.NO_GAME, client.MAP_ENDED), error
            if error.code == client.MAP_ENDED:
                # The bridge's episode is the old map's, or the map ended under the step.
                read_the_episode(bridge)
        assert time.monotonic() < deadline, "the server never loaded the map"
        time.sleep(0.1)


def host_again(mindustry_server: RunningServer, bridge: BridgeClient) -> int:
    """Host the launcher's map again, and return the tick after its first step of 1."""
    console(mindustry_server, f"host {server.DEFAULT_MAP} {server.DEFAULT_MODE}")
    return wait_for_a_step(bridge)


def wait_for_ticks_to_run(mindustry_server: RunningServer, after_tick: int) -> None:
    """Wait until the game's tick is past `after_tick`, so a step sent earlier has begun.

    A fixed sleep after sending the step is not enough on a loaded machine: the stop can reach the
    game before the step does, and the step then finds no map instead of ending with the map.
    """
    deadline = time.monotonic() + 30
    while float(run_script(mindustry_server, "Vars.state.tick")) <= after_tick:
        assert time.monotonic() < deadline, "the step never started running ticks"
        time.sleep(0.05)


@pytest.mark.usefixtures("fresh_map")
def test_a_stop_during_a_step_ends_the_step(
    mindustry_server: RunningServer, bridge: BridgeClient
) -> None:
    # The console's stop command leaves the map without a reset. The step must still end, with
    # the map-ended error, and the bridge must go on serving other connections. A step ends at a
    # game over, so the test starts on the fresh map the fixture gives it, with no enemy on it,
    # and turns the wave timer off: no wave can take the core before the stop comes.
    run_script(mindustry_server, "Vars.state.rules.waveTimer = false; 1")
    before = bridge.step(1).tick
    request_id = bridge.send_request(
        "step", {"ticks": client.MAX_STEP_TICKS, "episode": bridge.episode}
    )
    wait_for_ticks_to_run(mindustry_server, before)
    console(mindustry_server, "stop")
    reply = bridge.read_reply()
    assert_error(reply, request_id, client.MAP_ENDED)
    assert reply.error is not None
    assert re.fullmatch(
        rf"The map ended after \d+ of the {client.MAX_STEP_TICKS} ticks, so the step stopped\.",
        reply.error.message,
    ), reply.error.message
    with BridgeClient.connect(mindustry_server.port) as other:
        assert other.hello().protocol_version == envelope.PROTOCOL_VERSION
    wait_for_no_game(bridge)
    assert host_again(mindustry_server, bridge) == 1


@pytest.mark.usefixtures("fresh_map")
def test_a_step_with_no_map_is_refused_and_a_new_map_starts_paused(
    mindustry_server: RunningServer, bridge: BridgeClient
) -> None:
    console(mindustry_server, "stop")
    wait_for_no_game(bridge)
    # The new map starts at tick 0, and the plugin pauses it before it runs a tick, so the step's
    # one tick is the map's first.
    assert host_again(mindustry_server, bridge) == 1


# ---- observe ----

BUILDING_FIELDS = ["block", "x", "y", "rotation", "health", "team"]


def test_observe_finds_the_core_with_health_and_its_items(bridge: BridgeClient) -> None:
    observation = bridge.observe()
    core = observation.core
    assert core is not None
    assert core.health > 0
    # The launcher's map starts its core with 200 copper, and nothing on it gains or spends items
    # without a player or a command.
    assert core.items == {"copper": 200}
    # The core is a building too, at the same tile, on the observing team.
    at_core = [b for b in observation.buildings if (b.x, b.y) == (core.x, core.y)]
    assert len(at_core) == 1
    assert at_core[0].block == core.block
    assert at_core[0].team == observation.team
    assert at_core[0].health == core.health


def test_every_building_carries_all_five_fields(bridge: BridgeClient) -> None:
    result = bridge.call("observe")
    buildings = result["buildings"]
    assert buildings, "the map has no buildings"
    for building in buildings:
        assert list(building) == BUILDING_FIELDS, building
        # Health goes out with a fraction, so it reads as a float even when it is whole.
        assert isinstance(building["health"], float), building
    # The parser checks each field's type and the tile order.
    parsed = client.parse_observation(result)
    assert len(parsed.buildings) == len(buildings)


@pytest.mark.usefixtures("fresh_map")
def test_observe_runs_no_ticks_and_repeats_exactly(bridge: BridgeClient) -> None:
    tick = bridge.step(1).tick
    first = bridge.call("observe")
    second = bridge.call("observe")
    assert first["tick"] == tick
    # Same state, same bytes: member order, list order and every number match.
    assert json.dumps(first) == json.dumps(second)
    assert bridge.step(1).tick == tick + 1


@pytest.mark.usefixtures("fresh_map")
def test_the_wave_number_rises_by_one_when_the_countdown_runs_out(
    mindustry_server: RunningServer,
) -> None:
    with BridgeClient.connect(mindustry_server.port, timeout=STEP_READ_TIMEOUT_SECONDS) as bridge:
        before = bridge.observe()
        assert before.wave.counting, before.wave
        countdown = before.wave.countdown_ticks
        assert countdown > 1
        # One tick short of the countdown, the wave has not come yet.
        bridge.step(countdown - 1)
        almost = bridge.observe()
        assert almost.wave.number == before.wave.number
        assert almost.wave.countdown_ticks == 1
        # The last tick of the countdown runs the wave and starts the next countdown.
        bridge.step(1)
        after = bridge.observe()
        assert after.tick == before.tick + countdown
        assert after.wave.number == before.wave.number + 1
        assert after.wave.countdown_ticks > 1


def test_observe_refuses_params(bridge: BridgeClient) -> None:
    with pytest.raises(client.RemoteError) as caught:
        bridge.call("observe", {"x": 1})
    assert caught.value.code == envelope.INVALID_PARAMS
    assert str(caught.value) == f"observe takes no params. (code {envelope.INVALID_PARAMS})"
    # An empty params object is the same as none.
    assert client.parse_observation(bridge.call("observe", {})).core is not None


def host(mindustry_server: RunningServer, bridge: BridgeClient, map_name: str) -> None:
    """Stop the current map, host another built-in one in survival, and wait until it runs."""
    console(mindustry_server, "stop")
    wait_for_no_game(bridge)
    console(mindustry_server, f"host {map_name} {server.DEFAULT_MODE}")
    wait_for_a_step(bridge)


@pytest.mark.usefixtures("fresh_map")
def test_buildings_of_every_team_come_in_tile_order(
    mindustry_server: RunningServer, bridge: BridgeClient
) -> None:
    # The launcher's map starts with its core as the only building. Passage starts with buildings
    # on three teams, so it shows the order and the team field across more than one building.
    host(mindustry_server, bridge, "Passage")
    try:
        result = bridge.call("observe")
        for building in result["buildings"]:
            assert list(building) == BUILDING_FIELDS, building
        observation = client.parse_observation(result)
        tiles = [(b.y, b.x) for b in observation.buildings]
        assert tiles == sorted(tiles)
        assert {b.team for b in observation.buildings} == {"sharded", "crux", "derelict"}
        assert bridge.call("observe") == result
    finally:
        host_again(mindustry_server, bridge)


@pytest.mark.usefixtures("fresh_map")
def test_observe_with_no_map_is_refused(
    mindustry_server: RunningServer, bridge: BridgeClient
) -> None:
    console(mindustry_server, "stop")
    wait_for_no_game(bridge)
    with pytest.raises(client.RemoteError) as caught:
        bridge.observe()
    assert caught.value.code == client.NO_GAME
    assert "nothing to observe" in str(caught.value)
    host_again(mindustry_server, bridge)
    assert bridge.observe().core is not None


# ---- units and the coming waves ----

UNIT_FIELDS = ["type", "x", "y", "health", "team"]

_script_count = 0


def run_script(mindustry_server: RunningServer, script: str) -> str:
    """Run JavaScript in the server's console, wait until it has run, and return the value of
    its last statement. No statement but the last may hold a semicolon inside a string.

    The console runs each command on the game thread, between frames, so the bridge's next
    request sees what the script did. No tick runs, because the game stays paused.
    """
    global _script_count
    _script_count += 1
    marker = f"bulwark-script-{_script_count}"
    seen = len(mindustry_server.log)
    # The console logs the value of the script's last statement, so the marker goes in front.
    *body, last = script.split(";")
    console(mindustry_server, "js " + ";".join([*body, f' "{marker} " + ({last.strip()})']))
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        for line in mindustry_server.log[seen:]:
            if marker in line:
                # The session's log has no colour codes left: conftest.py takes them out.
                return line.split(marker, 1)[1].strip()
        time.sleep(0.05)
    tail = "".join(mindustry_server.log[-20:])
    pytest.fail(f"the script never finished. Last lines of the server's log:\n{tail}")


def unit_counts(observation: client.Observation) -> dict[tuple[str, str], int]:
    counts: dict[tuple[str, str], int] = {}
    for unit in observation.units:
        counts[unit.type, unit.team] = counts.get((unit.type, unit.team), 0) + 1
    return counts


def enemy_counts(wave: client.ComingWave) -> dict[tuple[str, str], int]:
    return {(enemy.type, enemy.team): enemy.count for enemy in wave.enemies}


def step_into_the_wave(bridge: BridgeClient) -> tuple[client.Observation, client.Observation]:
    """Observe, step to the tick that runs the next wave, and observe again."""
    before = bridge.observe()
    assert before.wave.counting, before.wave
    bridge.step(before.wave.countdown_ticks)
    after = bridge.observe()
    assert after.wave.number == before.wave.number + 1
    return before, after


@pytest.mark.usefixtures("fresh_map")
def test_the_first_wave_brings_the_enemies_the_coming_list_named(
    mindustry_server: RunningServer,
) -> None:
    with BridgeClient.connect(mindustry_server.port, timeout=STEP_READ_TIMEOUT_SECONDS) as bridge:
        # A fresh map, so the wave is the first and no unit is on the field yet.
        host(mindustry_server, bridge, server.DEFAULT_MAP)
        before, after = step_into_the_wave(bridge)
        assert before.wave.number == 1
        assert before.units == ()
        first = before.wave.coming[0]
        assert first.number == 1
        # Fork's wave rules give its first wave one dagger at each of its two spawn points.
        assert enemy_counts(first) == {("dagger", "crux"): 2}
        # The units on the field now are exactly the wave's enemies, with all four fields.
        assert unit_counts(after) == enemy_counts(first)
        for unit in bridge.call("observe")["units"]:
            assert list(unit) == UNIT_FIELDS, unit
            assert isinstance(unit["x"], float), unit
            assert isinstance(unit["health"], float), unit
        for unit in after.units:
            assert unit.health > 0
            assert unit.team == "crux"
        # The list moves on by one wave, and the waves after it stay as they were.
        assert after.wave.coming[: client.COMING_WAVES - 1] == before.wave.coming[1:]
        assert after.wave.coming[0].number == 2


@pytest.mark.usefixtures("fresh_map")
def test_the_coming_list_counts_flyers_teams_and_spawn_filters(
    mindustry_server: RunningServer,
) -> None:
    with BridgeClient.connect(mindustry_server.port, timeout=STEP_READ_TIMEOUT_SECONDS) as bridge:
        host(mindustry_server, bridge, server.DEFAULT_MAP)
        try:
            # Five groups in place of Fork's own: 3 flares, a dagger on the sharded team, a
            # dagger at the first spawn point only, a dagger anywhere, and a mace that starts
            # one wave later. Fork has two spawn points.
            groups = run_script(
                mindustry_server,
                "var flares = new SpawnGroup(UnitTypes.flare); flares.unitAmount = 3; "
                "var ours = new SpawnGroup(UnitTypes.dagger); ours.team = Team.sharded; "
                "var one = new SpawnGroup(UnitTypes.dagger); "
                "one.spawn = Vars.spawner.getSpawns().get(0).pos(); "
                "var any = new SpawnGroup(UnitTypes.dagger); "
                "var late = new SpawnGroup(UnitTypes.mace); late.begin = 1; "
                "Vars.state.rules.spawns = Seq.with(flares, ours, one, any, late); "
                "Vars.state.rules.spawns.size",
            )
            assert groups == "5"
            before, after = step_into_the_wave(bridge)
            first, second = before.wave.coming[0], before.wave.coming[1]
            assert first.enemies == (
                client.Enemy(type="dagger", team="crux", count=3),
                client.Enemy(type="dagger", team="sharded", count=2),
                client.Enemy(type="flare", team="crux", count=6),
            )
            assert enemy_counts(second) == {**enemy_counts(first), ("mace", "crux"): 2}
            assert unit_counts(after) == enemy_counts(first)
        finally:
            host_again(mindustry_server, bridge)


def test_units_come_in_the_same_order_whatever_order_they_spawned_in(
    mindustry_server: RunningServer, bridge: BridgeClient
) -> None:
    clear = "Groups.unit.copy(new Seq()).each(u => u.remove()); Groups.unit.size()"
    # Two units on one spot, a twin of one of them, and one a row further up. Each spawn order
    # gives the units new ids and a new place in the game's own unit list.
    spawns = [
        "UnitTypes.flare.spawn(Team.crux, 400, 480)",
        "UnitTypes.dagger.spawn(Team.crux, 400, 480)",
        "UnitTypes.dagger.spawn(Team.crux, 400, 480)",
        "UnitTypes.dagger.spawn(Team.sharded, 404, 472)",
    ]
    try:
        replies = []
        for order in (spawns, spawns[::-1]):
            assert run_script(mindustry_server, clear) == "0"
            assert run_script(mindustry_server, "; ".join([*order, "Groups.unit.size()"])) == "4"
            replies.append(bridge.call("observe")["units"])
        assert json.dumps(replies[0]) == json.dumps(replies[1])
        units = client.parse_observation(bridge.call("observe")).units
        assert [(u.type, u.team, u.x, u.y) for u in units] == [
            ("dagger", "sharded", 50.5, 59.0),
            ("dagger", "crux", 50.0, 60.0),
            ("dagger", "crux", 50.0, 60.0),
            ("flare", "crux", 50.0, 60.0),
        ]
    finally:
        run_script(mindustry_server, clear)


@pytest.mark.usefixtures("fresh_map")
def test_with_waves_off_the_list_still_names_what_a_forced_wave_spawns(
    mindustry_server: RunningServer,
) -> None:
    with BridgeClient.connect(mindustry_server.port, timeout=STEP_READ_TIMEOUT_SECONDS) as bridge:
        host(mindustry_server, bridge, server.DEFAULT_MAP)
        try:
            # With waves off, WaveSpawner spawns no ground units at the map's spawn points, but
            # still spawns air units there. So this tells the two kinds of spawn point apart.
            run_script(
                mindustry_server,
                "var flares = new SpawnGroup(UnitTypes.flare); "
                "var daggers = new SpawnGroup(UnitTypes.dagger); "
                "Vars.state.rules.spawns = Seq.with(flares, daggers); "
                "Vars.state.rules.waves = false; Vars.state.rules.spawns.size",
            )
            before = bridge.observe()
            assert not before.wave.counting
            assert enemy_counts(before.wave.coming[0]) == {("flare", "crux"): 2}
            # The server's runwave command runs the wave the same way.
            assert run_script(mindustry_server, "Vars.logic.runWave(); Vars.state.wave") == "2"
            after = bridge.observe()
            assert unit_counts(after) == enemy_counts(before.wave.coming[0])
        finally:
            host_again(mindustry_server, bridge)
