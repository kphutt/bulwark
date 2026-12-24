"""Unit tests for the reset message on the adapter's side. None of them starts a server."""

import copy
import json
import re
import socket
from collections.abc import Iterator
from typing import Any

import pytest

from bulwark_mindustry import client, envelope, framing, server
from bulwark_mindustry.client import BridgeClient

from .test_observation import sample

PLUGIN_SOURCE = server.PLUGIN_DIR / "src" / "main" / "java" / "bulwark" / "mindustry"


def first_observation() -> dict[str, Any]:
    observation = sample()
    observation["tick"] = 0
    return observation


def reset_result() -> dict[str, Any]:
    return {
        "map": "Fork",
        "seed": 42,
        "settings": {"mode": "survival"},
        "observation": first_observation(),
    }


@pytest.fixture
def pair() -> Iterator[tuple[BridgeClient, socket.socket]]:
    ours, theirs = socket.socketpair()
    ours.settimeout(5)
    theirs.settimeout(5)
    with BridgeClient(ours) as bridge, theirs:
        yield bridge, theirs


def read_request(sock: socket.socket) -> Any:
    prefix = sock.recv(4)
    return json.loads(sock.recv(framing.decode_prefix(prefix)))


def reply_with(sock: socket.socket, result: Any) -> None:
    reply = {"jsonrpc": "2.0", "id": 0, "result": result}
    sock.sendall(framing.encode_frame(json.dumps(reply).encode()))


def test_a_reset_result_reads_with_its_first_observation() -> None:
    result = client.parse_reset_result(reset_result())
    assert result.map == "Fork"
    assert result.seed == 42
    assert result.settings == {"mode": "survival"}
    assert result.observation == client.parse_observation(first_observation())


@pytest.mark.parametrize("seed", [0, client.MAX_SEED])
def test_the_seed_range_ends_are_allowed(seed: int) -> None:
    result = reset_result()
    result["seed"] = seed
    assert client.parse_reset_result(result).seed == seed


@pytest.mark.parametrize("mode", client.MODES)
def test_every_mode_reads(mode: str) -> None:
    result = reset_result()
    result["settings"] = {"mode": mode}
    assert client.parse_reset_result(result).settings == {"mode": mode}


def test_the_ground_setting_reads_when_the_first_observation_has_ground() -> None:
    result = reset_result()
    result["settings"] = {"mode": "survival", "ground": True}
    result["observation"] = {
        **{k: v for k, v in result["observation"].items() if k != "episode"},
        "ground": {"width": 1, "height": 1, "items": [], "tiles": "AQ=="},
        "episode": result["observation"]["episode"],
    }
    parsed = client.parse_reset_result(result)
    assert parsed.settings == {"mode": "survival", "ground": True}
    assert parsed.observation.ground is not None


@pytest.mark.parametrize("ground", [False, 1])
def test_a_ground_setting_that_is_not_true_is_refused(ground: Any) -> None:
    result = reset_result()
    result["settings"] = settings = {"mode": "survival", "ground": ground}
    message = f"the reset result's settings has ground only when it is true, got {settings!r}"
    with pytest.raises(envelope.ProtocolError, match=f"^{re.escape(message)}$"):
        client.parse_reset_result(result)


@pytest.mark.parametrize("settings", [{"ground": True, "mode": "survival"}, ["mode"]])
def test_settings_out_of_order_or_not_an_object_are_refused(settings: Any) -> None:
    result = reset_result()
    result["settings"] = settings
    message = (
        "the reset result's settings must be an object with the member mode, and ground after it "
        f"when ground was asked for, got {settings!r}"
    )
    with pytest.raises(envelope.ProtocolError, match=f"^{re.escape(message)}$"):
        client.parse_reset_result(result)


def test_a_ground_setting_without_ground_in_the_observation_is_refused() -> None:
    result = reset_result()
    result["settings"] = settings = {"mode": "survival", "ground": True}
    message = (
        "the reset result's observation has ground exactly when its settings do, "
        f"got settings {settings!r}"
    )
    with pytest.raises(envelope.ProtocolError, match=f"^{re.escape(message)}$"):
        client.parse_reset_result(result)


def test_ground_in_the_observation_without_the_setting_is_refused() -> None:
    result = reset_result()
    obs = result["observation"]
    result["observation"] = {
        **{k: v for k, v in obs.items() if k != "episode"},
        "ground": {"width": 1, "height": 1, "items": [], "tiles": "AQ=="},
        "episode": obs["episode"],
    }
    with pytest.raises(envelope.ProtocolError, match="has ground exactly when its settings do"):
        client.parse_reset_result(result)


def changed(name: str, value: Any) -> dict[str, Any]:
    result = reset_result()
    result[name] = value
    return result


def without(name: str) -> dict[str, Any]:
    result = reset_result()
    del result[name]
    return result


def reordered() -> dict[str, Any]:
    result = reset_result()
    return {name: result[name] for name in ("seed", "map", "settings", "observation")}


def at_tick(tick: int) -> dict[str, Any]:
    result = reset_result()
    result["observation"]["tick"] = tick
    return result


@pytest.mark.parametrize(
    ("result", "message"),
    [
        ([], "must be an object with the members map, seed, settings and observation"),
        (without("settings"), "must be an object with the members"),
        (reordered(), "in that order"),
        ({**reset_result(), "extra": 1}, "must be an object with the members"),
        (changed("map", ""), "map must be a name"),
        (changed("map", 3), "map must be a name"),
        (changed("seed", -1), "seed must be an integer from 0"),
        (changed("seed", client.MAX_SEED + 1), "seed must be an integer from 0"),
        (changed("seed", True), "seed must be an integer from 0"),
        (changed("seed", 4.0), "seed must be an integer from 0"),
        (changed("settings", []), "settings must be an object with the member mode"),
        (changed("settings", {}), "settings must be an object with the member mode"),
        (changed("settings", {"mode": "survival", "x": 1}), "settings must be an object"),
        (changed("settings", {"mode": "pvp"}), "mode must be one of survival, attack, sandbox"),
        (at_tick(1), "must be at tick 0, got tick 1"),
        (changed("observation", {}), "the observation's result must be an object"),
    ],
)
def test_a_malformed_reset_result_is_refused(result: Any, message: str) -> None:
    with pytest.raises(envelope.ProtocolError, match=re.escape(message)):
        client.parse_reset_result(copy.deepcopy(result))


def test_reset_sends_the_map_and_seed_only_when_no_settings_are_given(
    pair: tuple[BridgeClient, socket.socket],
) -> None:
    bridge, plugin = pair
    reply_with(plugin, reset_result())
    assert bridge.reset("Fork", 42).seed == 42
    assert read_request(plugin) == {
        "jsonrpc": "2.0",
        "id": 0,
        "method": "reset",
        "params": {"map": "Fork", "seed": 42},
    }


def test_reset_sends_the_settings_it_is_given(pair: tuple[BridgeClient, socket.socket]) -> None:
    bridge, plugin = pair
    result = reset_result()
    result["settings"] = {"mode": "sandbox"}
    reply_with(plugin, result)
    assert bridge.reset("Fork", 7, {"mode": "sandbox"}).settings == {"mode": "sandbox"}
    assert read_request(plugin)["params"] == {
        "map": "Fork",
        "seed": 7,
        "settings": {"mode": "sandbox"},
    }


def test_a_reset_sets_the_episode_the_client_sends_next(
    pair: tuple[BridgeClient, socket.socket],
) -> None:
    bridge, plugin = pair
    reply_with(plugin, reset_result())
    assert bridge.reset("Fork", 42).observation.episode == 3
    assert bridge.episode == 3


def test_a_refused_reset_raises_remote_error(pair: tuple[BridgeClient, socket.socket]) -> None:
    bridge, plugin = pair
    error = {"code": envelope.INVALID_PARAMS, "message": 'The server has no map named "Nowhere".'}
    reply = {"jsonrpc": "2.0", "id": 0, "error": error}
    plugin.sendall(framing.encode_frame(json.dumps(reply).encode()))
    with pytest.raises(client.RemoteError, match="no map named") as caught:
        bridge.reset("Nowhere", 1)
    assert caught.value.code == envelope.INVALID_PARAMS


def java_constant(name: str) -> str:
    source = (PLUGIN_SOURCE / "Reset.java").read_text(encoding="utf-8")
    match = re.search(rf"\b{name}\s*=\s*([^;]+);", source)
    assert match is not None, f"Reset.java has no {name}"
    return match.group(1).strip()


def test_the_plugin_and_adapter_agree_on_the_reset_constants() -> None:
    assert java_constant("MAX_SEED") == "(1L << 53) - 1"
    assert client.MAX_SEED == (1 << 53) - 1
    assert java_constant("MODES") == "List.of(" + ", ".join(f'"{m}"' for m in client.MODES) + ")"
    assert java_constant("DEFAULT_MODE") == f'"{client.DEFAULT_MODE}"'
