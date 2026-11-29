"""Unit tests for `repeat.main`: the calls it makes, the lines it prints and its verdict.

`serve_runs` is replaced by a fake that returns hand-made runs, so none of them starts a server.
The fake returns each server's runs in the order the real one does: the first run of every seed,
then the second run of every seed, and so on.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import pytest

from bulwark_mindustry import client, envelope, framing, repeat, server
from bulwark_mindustry.repeat import Run, Step

OVER = "game over at tick 20, won by crux"
NO_ANSWER = "no pair differs, but some runs ended early, so this is not a full answer"


def observation(tick: int, x: float) -> dict[str, Any]:
    return {
        "tick": tick,
        "team": "sharded",
        "wave": {"number": 2},
        "core": {"x": 1, "y": 2},
        "units": [{"type": "dagger", "x": x, "team": "crux"}],
        "buildings": [{"block": "duo", "team": "sharded"}],
    }


def make_run(
    seed: int,
    ticks: Sequence[int] = (0, 10, 20),
    x: float | None = None,
    ended: str | None = None,
    over: str | None = None,
) -> Run:
    """A run whose last step has a unit at `x`: two runs differ at that step if `x` does. By
    default `x` depends on the seed, so runs of different seeds differ."""
    last = 3.5 + seed if x is None else x
    steps = []
    for tick in ticks:
        value = observation(tick, last if tick == ticks[-1] else 3.5)
        steps.append(Step(tick, (), value, repeat.digest(value)))
    return Run(seed=seed, steps=tuple(steps), ended=ended, over=over)


def run_main(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    servers: list[list[Run]],
    *argv: str,
) -> tuple[int, list[str], str, list[tuple[Any, ...]]]:
    """Run `main` with one fake server's runs per `serve_runs` call. Return its exit code, its
    stdout lines, its stderr and the arguments of each `serve_runs` call."""
    calls: list[tuple[Any, ...]] = []
    queue = list(servers)

    def fake(map_name: str, seeds: Sequence[int], runs: int, ticks: int, step: int) -> list[Run]:
        calls.append((map_name, tuple(seeds), runs, ticks, step))
        return queue.pop(0)

    monkeypatch.setattr(repeat, "serve_runs", fake)
    code = repeat.main(list(argv))
    out, err = capsys.readouterr()
    return code, out.splitlines(), err, calls


def test_main_starts_each_server_with_the_arguments_it_was_given(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    servers = [[make_run(1), make_run(2), make_run(1), make_run(2)] for _ in range(3)]
    code, lines, _, calls = run_main(
        monkeypatch,
        capsys,
        servers,
        *("--map", "Glacier", "--seeds", "1", "2", "--servers", "3", "--runs", "2"),
        *("--ticks", "99", "--step-ticks", "7"),
    )
    assert code == 0
    assert calls == [("Glacier", (1, 2), 2, 99, 7)] * 3
    assert [line for line in lines if line.endswith(": starting")] == [
        "server 1: starting",
        "server 2: starting",
        "server 3: starting",
    ]


def test_main_uses_the_module_defaults_without_arguments(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    one = [make_run(s) for _ in range(repeat.RUNS_PER_SERVER) for s in repeat.SEEDS]
    code, _, _, calls = run_main(monkeypatch, capsys, [one] * repeat.SERVERS)
    assert code == 0
    assert (
        calls
        == [(repeat.MAP, repeat.SEEDS, repeat.RUNS_PER_SERVER, repeat.TICKS, repeat.STEP_TICKS)]
        * repeat.SERVERS
    )


def test_main_prints_each_servers_header_and_run_summaries_before_any_comparison(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    servers = [[make_run(1), make_run(2)], [make_run(1), make_run(2)]]
    code, lines, _, _ = run_main(
        monkeypatch, capsys, servers, "--seeds", "1", "2", "--runs", "1", "--servers", "2"
    )
    assert code == 0
    assert lines[:6] == [
        "server 1: starting",
        f"server 1, {repeat.summary(servers[0][0])}",
        f"server 1, {repeat.summary(servers[0][1])}",
        "server 2: starting",
        f"server 2, {repeat.summary(servers[1][0])}",
        f"server 2, {repeat.summary(servers[1][1])}",
    ]
    assert len(lines) == 6 + 2 + 1


def test_runs_that_all_repeat_give_one_line_each_and_the_repeat_verdict(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    servers = [[make_run(1), make_run(1)], [make_run(1), make_run(1)]]
    code, lines, err, _ = run_main(monkeypatch, capsys, servers, "--seeds", "1", "--servers", "2")
    assert code == 0
    assert err == ""
    assert lines[-5:] == [
        "seed 1, server 1, run 1 against run 2: repeat, 3 steps identical",
        "seed 1, server 2, run 1 against run 2: repeat, 3 steps identical",
        "seed 1, run 1, server 1 against server 2: repeat, 3 steps identical",
        "seed 1, run 2, server 1 against server 2: repeat, 3 steps identical",
        "every pair repeats",
    ]


def test_runs_that_end_in_the_same_game_over_count_as_a_repeat(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    servers = [
        [make_run(1, over=OVER), make_run(1, over=OVER)],
        [make_run(1, over=OVER), make_run(1, over=OVER)],
    ]
    code, lines, _, _ = run_main(monkeypatch, capsys, servers, "--seeds", "1", "--servers", "2")
    assert code == 0
    assert lines[-5:] == [
        f"seed 1, server 1, run 1 against run 2: repeat, 3 steps identical, to the {OVER}",
        f"seed 1, server 2, run 1 against run 2: repeat, 3 steps identical, to the {OVER}",
        f"seed 1, run 1, server 1 against server 2: repeat, 3 steps identical, to the {OVER}",
        f"seed 1, run 2, server 1 against server 2: repeat, 3 steps identical, to the {OVER}",
        "every pair repeats",
    ]


def test_a_difference_between_runs_on_one_server_is_the_verdict(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    servers = [[make_run(1), make_run(1, x=9.0)]]
    code, lines, _, _ = run_main(monkeypatch, capsys, servers, "--seeds", "1", "--servers", "1")
    assert code == 0
    assert lines[-3:] == [
        "seed 1, server 1, run 1 against run 2: differ first at step 2 (tick 20) of 3 and 3",
        "  units[0].x: 4.5 against 9.0",
        "some pairs differ",
    ]


def test_a_difference_between_servers_is_the_verdict(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    servers = [[make_run(1)], [make_run(1, x=9.0)]]
    code, lines, _, _ = run_main(
        monkeypatch, capsys, servers, "--seeds", "1", "--servers", "2", "--runs", "1"
    )
    assert code == 0
    assert lines[-3:] == [
        "seed 1, run 1, server 1 against server 2: differ first at step 2 (tick 20) of 3 and 3",
        "  units[0].x: 4.5 against 9.0",
        "some pairs differ",
    ]


def test_a_game_over_that_differs_between_runs_on_one_server_is_a_difference(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    servers = [[make_run(1, over=OVER), make_run(1)]]
    code, lines, _, _ = run_main(monkeypatch, capsys, servers, "--seeds", "1", "--servers", "1")
    assert code == 0
    assert lines[-3:] == [
        "seed 1, server 1, run 1 against run 2: differ first at step 2 (tick 20) of 3 and 3",
        f'  game_over: "{OVER}" against null',
        "some pairs differ",
    ]


def test_a_game_over_that_differs_between_servers_is_a_difference(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    servers = [[make_run(1)], [make_run(1, over=OVER)]]
    code, lines, _, _ = run_main(
        monkeypatch, capsys, servers, "--seeds", "1", "--servers", "2", "--runs", "1"
    )
    assert code == 0
    assert lines[-3:] == [
        "seed 1, run 1, server 1 against server 2: differ first at step 2 (tick 20) of 3 and 3",
        f'  game_over: null against "{OVER}"',
        "some pairs differ",
    ]


def test_runs_that_stop_at_different_steps_on_one_server_are_not_a_difference(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    cut = make_run(1, ticks=(0, 10), x=3.5, ended="the map ended")
    code, lines, _, _ = run_main(
        monkeypatch, capsys, [[make_run(1), cut]], "--seeds", "1", "--servers", "1"
    )
    assert code == 0
    assert lines[-3:] == [
        "seed 1, server 1, run 1 against run 2: differ first at step 2 (tick 20) of 3 and 2",
        "  every step both runs have is identical, but one run ended early: the map ended",
        NO_ANSWER,
    ]


def test_runs_that_stop_at_different_steps_on_two_servers_are_not_a_difference(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    cut = make_run(1, ticks=(0, 10), x=3.5, ended="the map ended")
    code, lines, _, _ = run_main(
        monkeypatch, capsys, [[make_run(1)], [cut]], "--seeds", "1", "--servers", "2", "--runs", "1"
    )
    assert code == 0
    assert lines[-3:] == [
        "seed 1, run 1, server 1 against server 2: differ first at step 2 (tick 20) of 3 and 2",
        "  every step both runs have is identical, but one run ended early: the map ended",
        NO_ANSWER,
    ]


def test_runs_that_ended_early_with_the_same_steps_are_not_a_repeat_on_one_server(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    servers = [[make_run(1, ended="refused"), make_run(1, ended="refused")]]
    code, lines, _, _ = run_main(monkeypatch, capsys, servers, "--seeds", "1", "--servers", "1")
    assert code == 0
    assert lines[-2:] == [
        "seed 1, server 1, run 1 against run 2: 3 steps identical, but no answer, as the runs "
        "ended early: refused",
        NO_ANSWER,
    ]


def test_runs_that_ended_early_with_the_same_steps_are_not_a_repeat_on_two_servers(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    servers = [[make_run(1)], [make_run(1, ended="refused")]]
    code, lines, _, _ = run_main(
        monkeypatch, capsys, servers, "--seeds", "1", "--servers", "2", "--runs", "1"
    )
    assert code == 0
    assert lines[-2:] == [
        "seed 1, run 1, server 1 against server 2: 3 steps identical, but no answer, as the runs "
        "ended early: refused",
        NO_ANSWER,
    ]


def test_a_difference_outweighs_an_early_end_in_another_pair(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    servers = [[make_run(1), make_run(1, ended="refused")], [make_run(1), make_run(1, x=9.0)]]
    code, lines, _, _ = run_main(monkeypatch, capsys, servers, "--seeds", "1", "--servers", "2")
    assert code == 0
    assert lines[-1] == "some pairs differ"


def test_one_run_on_one_server_has_no_pairs_to_compare(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    code, lines, _, _ = run_main(
        monkeypatch, capsys, [[make_run(1)]], "--seeds", "1", "--servers", "1", "--runs", "1"
    )
    assert code == 0
    assert lines[-1] == "no pairs to compare: give more than one run or server"
    assert lines[-2].startswith("server 1, seed 1:")


def test_each_run_is_paired_with_the_first_run_of_its_own_seed(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Per server the runs come as run 1 of seeds 1 and 2, then run 2 of both, then run 3 of both.
    # Only seed 2's third run on server 2 differs, so a wrong pairing names the wrong pair.
    one = [make_run(1), make_run(2), make_run(1), make_run(2), make_run(1), make_run(2)]
    two = [make_run(1), make_run(2), make_run(1), make_run(2), make_run(1), make_run(2, x=9.0)]
    code, lines, _, calls = run_main(
        monkeypatch, capsys, [one, two], "--seeds", "1", "2", "--runs", "3", "--servers", "2"
    )
    assert code == 0
    assert calls == [("Fork", (1, 2), 3, repeat.TICKS, repeat.STEP_TICKS)] * 2
    comparisons = [line for line in lines if " against " in line and not line.startswith("  ")]
    assert [line.split(":")[0] for line in comparisons] == [
        "seed 1, server 1, run 1 against run 2",
        "seed 2, server 1, run 1 against run 2",
        "seed 1, server 1, run 1 against run 3",
        "seed 2, server 1, run 1 against run 3",
        "seed 1, server 2, run 1 against run 2",
        "seed 2, server 2, run 1 against run 2",
        "seed 1, server 2, run 1 against run 3",
        "seed 2, server 2, run 1 against run 3",
        "seed 1, run 1, server 1 against server 2",
        "seed 2, run 1, server 1 against server 2",
        "seed 1, run 2, server 1 against server 2",
        "seed 2, run 2, server 1 against server 2",
        "seed 1, run 3, server 1 against server 2",
        "seed 2, run 3, server 1 against server 2",
    ]
    assert [line.split(":")[0] for line in comparisons if "differ first" in line] == [
        "seed 2, server 2, run 1 against run 3",
        "seed 2, run 3, server 1 against server 2",
    ]
    assert lines[-1] == "some pairs differ"


@pytest.mark.parametrize(
    "error",
    [
        server.LauncherError("no java"),
        OSError("no port"),
        client.RemoteError(1, envelope.ErrorObject(-1, "refused")),
        client.ConnectionClosedError("closed"),
        envelope.ProtocolError("bad envelope"),
        framing.FramingError("bad frame"),
        framing.StreamEndedError("ended"),
    ],
    ids=lambda error: type(error).__name__,
)
def test_a_failed_server_prints_the_error_and_exits_with_one(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], error: Exception
) -> None:
    calls = 0

    def fake(*_: Any) -> list[Run]:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise error
        return [make_run(1), make_run(1)]

    monkeypatch.setattr(repeat, "serve_runs", fake)
    code = repeat.main(["--seeds", "1", "--servers", "3"])
    out, err = capsys.readouterr()
    assert code == 1
    assert err == f"error: {error}\n"
    assert out.count("starting") == 2
    assert "server 1, seed 1:" in out
    assert "server 3" not in out
    assert "against" not in out
    assert "pair" not in out


def test_main_refuses_arguments_below_one(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def fail(*_: Any) -> list[Run]:
        raise AssertionError("no server should start")

    monkeypatch.setattr(repeat, "serve_runs", fail)
    for flag in ("--servers", "--runs", "--ticks", "--step-ticks"):
        with pytest.raises(SystemExit) as exit_info:
            repeat.main([flag, "0"])
        assert exit_info.value.code == 2
        assert "must each be at least 1" in capsys.readouterr().err


def test_an_early_difference_between_runs_on_one_server_is_not_hidden_by_later_pairs(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    runs = [make_run(1), make_run(2), make_run(1, x=9.0), make_run(2), make_run(1), make_run(2)]
    code, lines, _, _ = run_main(
        monkeypatch, capsys, [runs], "--seeds", "1", "2", "--runs", "3", "--servers", "1"
    )
    assert code == 0
    assert [line.split(":")[0] for line in lines if "differ first" in line] == [
        "seed 1, server 1, run 1 against run 2"
    ]
    assert lines[-1] == "some pairs differ"


def test_an_early_difference_between_servers_is_not_hidden_by_later_pairs(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    servers = [[make_run(1), make_run(2)], [make_run(1, x=9.0), make_run(2)]]
    code, lines, _, _ = run_main(
        monkeypatch, capsys, servers, "--seeds", "1", "2", "--runs", "1", "--servers", "2"
    )
    assert code == 0
    assert [line.split(":")[0] for line in lines if "differ first" in line] == [
        "seed 1, run 1, server 1 against server 2"
    ]
    assert lines[-3:] == [
        "  units[0].x: 4.5 against 9.0",
        "seed 2, run 1, server 1 against server 2: repeat, 3 steps identical",
        "some pairs differ",
    ]


def test_runs_of_different_seeds_that_each_repeat_give_the_repeat_verdict(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    servers = [[make_run(1), make_run(2)], [make_run(1), make_run(2)]]
    code, lines, _, _ = run_main(
        monkeypatch, capsys, servers, "--seeds", "1", "2", "--runs", "1", "--servers", "2"
    )
    assert code == 0
    assert lines[-3:] == [
        "seed 1, run 1, server 1 against server 2: repeat, 3 steps identical",
        "seed 2, run 1, server 1 against server 2: repeat, 3 steps identical",
        "every pair repeats",
    ]


def test_every_server_is_compared_with_server_1(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Server 2 differs from server 1 and server 3 matches server 1, so a comparison with any other
    # server names a difference between servers 1 and 3. Then the other way round.
    servers = [[make_run(1)], [make_run(1, x=9.0)], [make_run(1)]]
    code, lines, _, _ = run_main(
        monkeypatch, capsys, servers, "--seeds", "1", "--servers", "3", "--runs", "1"
    )
    assert code == 0
    assert lines[-4:] == [
        "seed 1, run 1, server 1 against server 2: differ first at step 2 (tick 20) of 3 and 3",
        "  units[0].x: 4.5 against 9.0",
        "seed 1, run 1, server 1 against server 3: repeat, 3 steps identical",
        "some pairs differ",
    ]
    servers = [[make_run(1)], [make_run(1)], [make_run(1, x=9.0)]]
    code, lines, _, _ = run_main(
        monkeypatch, capsys, servers, "--seeds", "1", "--servers", "3", "--runs", "1"
    )
    assert code == 0
    assert lines[-4:] == [
        "seed 1, run 1, server 1 against server 2: repeat, 3 steps identical",
        "seed 1, run 1, server 1 against server 3: differ first at step 2 (tick 20) of 3 and 3",
        "  units[0].x: 4.5 against 9.0",
        "some pairs differ",
    ]


def test_a_run_ended_early_on_server_1_is_not_a_repeat_on_two_servers(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    servers = [[make_run(1, ended="refused")], [make_run(1)]]
    code, lines, _, _ = run_main(
        monkeypatch, capsys, servers, "--seeds", "1", "--servers", "2", "--runs", "1"
    )
    assert code == 0
    assert lines[-1] == NO_ANSWER


def test_a_difference_from_server_1_counts_when_the_server_between_ended_early(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Server 2 stops before the step where server 3 differs from server 1, so comparing server 3
    # with server 2 finds no difference.
    cut = make_run(1, ticks=(0, 10), x=3.5, ended="the map ended")
    servers = [[make_run(1)], [cut], [make_run(1, x=9.0)]]
    code, lines, _, _ = run_main(
        monkeypatch, capsys, servers, "--seeds", "1", "--servers", "3", "--runs", "1"
    )
    assert code == 0
    assert lines[-1] == "some pairs differ"
