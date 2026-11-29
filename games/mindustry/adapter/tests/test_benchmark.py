from __future__ import annotations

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
