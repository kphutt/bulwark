from __future__ import annotations

from typing import Any

import pytest

from bulwark_mindustry import benchmark, client


def test_ticks_per_second_divides_ticks_by_seconds() -> None:
    assert benchmark.ticks_per_second(10_000, 0.5) == 20_000


@pytest.mark.parametrize(("ticks", "seconds"), [(0, 1.0), (10, 0.0), (10, -1.0)])
def test_ticks_per_second_refuses_bad_input(ticks: int, seconds: float) -> None:
    with pytest.raises(ValueError, match="must be"):
        benchmark.ticks_per_second(ticks, seconds)


def test_median_of_an_odd_count_is_the_middle_rate() -> None:
    assert benchmark.median_rate([30.0, 10.0, 20.0]) == 20.0


def test_median_of_an_even_count_is_the_mean_of_the_middle_two() -> None:
    assert benchmark.median_rate([10.0, 40.0, 20.0, 30.0]) == 25.0


def test_median_of_no_runs_is_refused() -> None:
    with pytest.raises(ValueError, match="no runs"):
        benchmark.median_rate([])


def test_the_listening_port_is_read_from_the_plugins_line() -> None:
    line = f"[I] {client.LISTENING_LINE}127.0.0.1:54321\n"
    assert benchmark.parse_listening_port(line) == 54321


def test_another_line_has_no_listening_port() -> None:
    assert benchmark.parse_listening_port("Server loaded.") is None


def test_the_machine_description_names_cpu_and_os() -> None:
    text = benchmark.describe_machine()
    assert "CPU:" in text
    assert "OS:" in text


class _Alive:
    def poll(self) -> None:
        return None


def test_wait_for_port_finds_a_line_that_arrives_while_it_scans() -> None:
    class GrowingLog(list[str]):
        def __getitem__(self, index):  # type: ignore[no-untyped-def]
            item = super().__getitem__(index)
            if index == 0 and len(self) == 1:
                self.append(f"{client.LISTENING_LINE}127.0.0.1:5555\n")
            return item

    log = GrowingLog(["starting\n"])
    assert benchmark._wait_for_port(_Alive(), log) == 5555  # type: ignore[arg-type]


def test_main_reports_a_dropped_connection_as_an_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    class Process:
        stdin = None

        def poll(self) -> int:
            return 0

    monkeypatch.setattr(benchmark, "_start", lambda _map: (Process(), []))
    monkeypatch.setattr(benchmark, "_wait_for_port", lambda _p, _l: 1)

    def dropped(_port: int, _runs: int, **_kwargs: Any) -> list[float]:
        raise client.ConnectionClosedError("the plugin closed the connection")

    monkeypatch.setattr(benchmark, "measure", dropped)
    assert benchmark.main([]) == 1
    assert "the plugin closed the connection" in capsys.readouterr().err


def test_main_reports_a_step_cut_short_as_an_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    class Process:
        stdin = None

        def poll(self) -> int:
            return 0

    monkeypatch.setattr(benchmark, "_start", lambda _map: (Process(), []))
    monkeypatch.setattr(benchmark, "_wait_for_port", lambda _p, _l: 1)

    def cut_short(_port: int, _runs: int, **_kwargs: Any) -> list[float]:
        raise benchmark.StepCutShortError("the game ended at tick 9")

    monkeypatch.setattr(benchmark, "measure", cut_short)
    assert benchmark.main([]) == 1
    assert "the game ended at tick 9" in capsys.readouterr().err


class FakeBridge:
    """Steps like the plugin: each step runs its ticks, up to the tick the game ends in, if any.

    `short_by` takes ticks off every step after the warm-up, as a map change could.
    """

    def __init__(self, game_over_at: int | None = None, short_by: int = 0) -> None:
        self.tick = 0
        self.game_over_at = game_over_at
        self.short_by = short_by
        self.steps = 0
        self.calls: list[str] = []

    def observe(self) -> None:
        self.calls.append("observe")

    def step(self, ticks: int) -> client.StepReply:
        self.calls.append("step")
        target = self.tick + ticks - (self.short_by if self.steps else 0)
        self.steps += 1
        over = self.game_over_at is not None and target >= self.game_over_at
        if over and self.game_over_at is not None:
            target = max(self.tick, self.game_over_at)
        self.tick = target
        return client.StepReply(tick=self.tick, game_over=over, winner="crux" if over else None)


def test_measure_returns_one_rate_per_run_and_runs_the_hook_after_the_warmup() -> None:
    bridge = FakeBridge()
    rates = benchmark.measure_on(
        bridge,  # type: ignore[arg-type]
        3,
        100,
        after_warmup=lambda: bridge.calls.append("hook"),
    )
    assert len(rates) == 3
    assert all(rate > 0 for rate in rates)
    assert bridge.calls == ["observe", "step", "hook", "step", "step", "step"]
    assert bridge.tick == benchmark.WARMUP_TICKS + 300


def test_measure_refuses_a_run_whose_game_ends_part_way() -> None:
    bridge = FakeBridge(game_over_at=benchmark.WARMUP_TICKS + 150)
    with pytest.raises(benchmark.StepCutShortError, match="game ended at tick 2,150, won by crux"):
        benchmark.measure_on(bridge, 5, 100)  # type: ignore[arg-type]
    # The second timed step ended at the game over, and no later step was sent.
    assert bridge.calls == ["observe", "step", "step", "step"]


def test_measure_refuses_a_game_over_in_a_timed_steps_last_tick() -> None:
    # The step ran every tick it asked for, but the game is over, so later steps would run none.
    bridge = FakeBridge(game_over_at=benchmark.WARMUP_TICKS + 100)
    with pytest.raises(benchmark.StepCutShortError, match="game ended"):
        benchmark.measure_on(bridge, 2, 100)  # type: ignore[arg-type]


def test_measure_refuses_a_game_over_during_the_warmup() -> None:
    bridge = FakeBridge(game_over_at=10)
    with pytest.raises(benchmark.StepCutShortError, match="during the warm-up"):
        benchmark.measure_on(bridge, 2, 100)  # type: ignore[arg-type]


def test_measure_refuses_a_step_that_ran_short_with_no_game_over() -> None:
    bridge = FakeBridge(short_by=1)
    with pytest.raises(benchmark.StepCutShortError, match="ended at tick 2,099"):
        benchmark.measure_on(bridge, 2, 100)  # type: ignore[arg-type]


def test_a_step_past_its_ticks_is_refused_too() -> None:
    reply = client.StepReply(tick=205, game_over=False, winner=None)
    with pytest.raises(benchmark.StepCutShortError):
        benchmark.check_step(reply, 100, 100)


def test_a_full_step_returns_its_end_tick() -> None:
    reply = client.StepReply(tick=200, game_over=False, winner=None)
    assert benchmark.check_step(reply, 100, 100) == 200
