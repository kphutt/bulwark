"""Edge cases for run records: values that would not read back the same (decision 0004)."""

import json
from pathlib import Path
from types import MappingProxyType
from typing import Any

import pytest

from bulwark_core.adapter import Capabilities, ResetResult, Seeded
from bulwark_core.runs import Distribution, RunRecordError, read_run, start_run

COMMIT = "3f5a9c1e8b2d4f60718293a4b5c6d7e8f9012345"
CAPABILITIES = Capabilities(can_pause=True, fixed_step=True, seeded=Seeded.YES)
LONE = "\ud800"  # a lone surrogate: a Python str that cannot be encoded as UTF-8


def make(runs_dir: Path, **over: Any) -> Path:
    args: dict[str, Any] = {
        "run": "20261128-213455-3fa9c1",
        "game": "g",
        "pack": Distribution("p", "1"),
        "core": Distribution("c", "1"),
        "map": "m",
        "seed": 1,
        "settings": {},
        "capabilities": CAPABILITIES,
        "commit": COMMIT,
        "diff": b"",
    }
    args.update(over)
    folder, _ = start_run(runs_dir, **args)
    return folder


@pytest.mark.parametrize(
    ("settings", "message"),
    [
        ({"x": LONE}, "text that is not valid Unicode"),
        ({LONE: 1}, "text that is not valid Unicode"),
        ({1: "a"}, "a key that is not a string"),
        ({"nested": {2: "a"}}, "a key that is not a string"),
        ({"x": [float("inf")]}, "a number that is not finite"),
        ({"x": {"y": float("-inf")}}, "a number that is not finite"),
        ({"x": b"bytes"}, "a bytes, which JSON cannot hold"),
        ({"x": {1, 2}}, "a set, which JSON cannot hold"),
    ],
)
def test_settings_that_would_not_read_back_are_refused_before_any_folder(
    tmp_path: Path, settings: dict[Any, Any], message: str
) -> None:
    runs = tmp_path / "runs"
    with pytest.raises(RunRecordError, match=message):
        make(runs, diff=b"patch", settings=settings)
    assert not runs.exists()


@pytest.mark.parametrize(
    "over",
    [
        {"game": LONE},
        {"map": LONE},
        {"pack": Distribution(LONE, "1")},
        {"core": Distribution("c", LONE)},
    ],
)
def test_bad_text_in_other_fields_is_refused_before_any_folder(
    tmp_path: Path, over: dict[str, Any]
) -> None:
    runs = tmp_path / "runs"
    with pytest.raises(
        RunRecordError, match=r"(game|map|pack or core) holds text that is not valid Unicode"
    ):
        make(runs, **over)
    assert not runs.exists()


def test_nested_settings_round_trip(tmp_path: Path) -> None:
    settings: dict[str, Any] = {"a": [1, 2.5, None, True, "s", {"b": []}], "c": {}}
    assert read_run(make(tmp_path / "runs", settings=settings)).settings == settings


def test_reader_refuses_overflowing_numbers_and_duplicate_keys(tmp_path: Path) -> None:
    folder = make(tmp_path / "a", settings={"a": 1})
    path = folder / "run.json"
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace('"a": 1', '"a": 1e999'), encoding="utf-8")
    with pytest.raises(RunRecordError, match="too large"):
        read_run(folder)
    path.write_text(text.replace('"a": 1', '"a": 1, "a": 2'), encoding="utf-8")
    with pytest.raises(RunRecordError, match="duplicate key"):
        read_run(folder)
    path.write_text(text, encoding="utf-8")
    assert read_run(folder).settings == {"a": 1}


def test_reader_refuses_lone_surrogate_escapes_the_writer_refuses(tmp_path: Path) -> None:
    folder = make(tmp_path / "a", settings={"a": "x"})
    path = folder / "run.json"
    text = path.read_text(encoding="utf-8")
    for old, new in (('"a": "x"', '"a": "\\ud800"'), ('"a":', '"\\udcff":'), ('"m"', '"\\ud800"')):
        path.write_text(text.replace(old, new), encoding="utf-8")
        with pytest.raises(RunRecordError, match="Unicode"):
            read_run(folder)


def test_settings_that_hold_themselves_are_refused(tmp_path: Path) -> None:
    loop: dict[str, Any] = {}
    loop["self"] = loop
    deep: Any = []
    for _ in range(100_000):
        deep = [deep]
    runs = tmp_path / "runs"
    for settings in (loop, {"x": deep}):
        with pytest.raises(RunRecordError, match="nest too deeply, or hold themselves"):
            make(runs, settings=settings)
    assert not runs.exists()


def test_deeply_nested_record_is_refused_by_the_reader(tmp_path: Path) -> None:
    folder = make(tmp_path / "a", settings={"a": 1})
    path = folder / "run.json"
    text = path.read_text(encoding="utf-8")
    path.write_text(
        text.replace('"a": 1', '"a": ' + "[" * 100_000 + "]" * 100_000), encoding="utf-8"
    )
    with pytest.raises(RunRecordError, match="nests too deeply"):
        read_run(folder)


@pytest.mark.parametrize("run", ["٢٠٢٦١١٢٨-213455-3fa9c1", "20261128-٢١٣٤٥٥-3fa9c1"])
def test_run_id_digits_are_ascii_only(tmp_path: Path, run: str) -> None:
    runs = tmp_path / "runs"
    with pytest.raises(RunRecordError, match="YYYYMMDD"):
        make(runs, run=run)
    assert not runs.exists()


def test_format_version_with_non_ascii_digits_is_not_a_known_version(tmp_path: Path) -> None:
    folder = make(tmp_path / "a")
    path = folder / "run.json"
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace("bulwark-run/2", "bulwark-run/٢"), encoding="utf-8")
    with pytest.raises(RunRecordError, match="not a bulwark run record"):
        read_run(folder)


def test_settings_from_a_reset_result_go_into_the_record_as_they_are(tmp_path: Path) -> None:
    reset = ResetResult(settings={"difficulty": "normal", "limit": 3}, observation=b"")
    folder, record = start_run(
        tmp_path / "runs",
        run="20261128-213455-3fa9c1",
        game="g",
        pack=Distribution("p", "1"),
        core=Distribution("c", "1"),
        map="m",
        seed=1,
        settings=reset.settings,
        capabilities=CAPABILITIES,
        commit=COMMIT,
        diff=b"",
    )
    written = json.loads((folder / "run.json").read_text(encoding="utf-8"))
    assert written["settings"] == {"difficulty": "normal", "limit": 3}
    assert type(record.settings) is dict
    assert read_run(folder).settings == {"difficulty": "normal", "limit": 3}


def test_the_record_keeps_its_own_copy_of_the_settings(tmp_path: Path) -> None:
    settings: dict[str, Any] = {"a": 1}
    folder = make(tmp_path / "runs", settings=settings)
    settings["a"] = 2
    assert read_run(folder).settings == {"a": 1}


def test_any_mapping_of_settings_is_taken(tmp_path: Path) -> None:
    folder = make(tmp_path / "runs", settings=MappingProxyType({"a": 1}))
    assert read_run(folder).settings == {"a": 1}


@pytest.mark.parametrize("settings", [[], [("a", 1)], "a", None])
def test_settings_that_are_not_a_mapping_are_refused_before_any_folder(
    tmp_path: Path, settings: object
) -> None:
    runs = tmp_path / "runs"
    with pytest.raises(RunRecordError, match="settings must be an object"):
        make(runs, settings=settings)
    assert not runs.exists()
