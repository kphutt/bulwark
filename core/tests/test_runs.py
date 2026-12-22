"""Tests for run folders and run records (decision 0004)."""

import hashlib
import json
import re
import threading
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from types import MappingProxyType
from typing import Any

import pytest

from bulwark_core.adapter import Capabilities, Seeded
from bulwark_core.runs import (
    MAX_SEED,
    CodeRef,
    Distribution,
    RunFolderExistsError,
    RunRecord,
    RunRecordError,
    UnknownFormatError,
    list_runs,
    new_run_id,
    read_run,
    start_run,
)

COMMIT = "3f5a9c1e8b2d4f60718293a4b5c6d7e8f9012345"
RUN_ID = "20261128-213455-3fa9c1"
CAPABILITIES = Capabilities(can_pause=True, fixed_step=False, seeded=Seeded.UNMEASURED)

# A version 1 record as decision 0004 shows it, kept as text so no writer can change it.
RECORD_V1 = """{
  "format": "bulwark-run/1",
  "run": "20261128-213455-3fa9c1",
  "game": "mindustry",
  "pack": {"name": "bulwark-mindustry", "version": "0.1.0"},
  "core": {"name": "bulwark-core", "version": "0.1.0"},
  "map": "groundZero",
  "seed": 42,
  "settings": {"steps_per_decision": 60, "max_steps": 36000},
  "code": {"commit": "3f5a9c1e8b2d4f60718293a4b5c6d7e8f9012345", "diff": null}
}
"""


def make(runs_dir: Path, **over: Any) -> tuple[Path, RunRecord]:
    args: dict[str, Any] = {
        "run": RUN_ID,
        "game": "mindustry",
        "pack": Distribution("bulwark-mindustry", "0.1.0"),
        "core": Distribution("bulwark-core", "0.1.0"),
        "map": "groundZero",
        "seed": 42,
        "settings": {"steps_per_decision": 60, "name": "café ☃"},
        "capabilities": CAPABILITIES,
        "commit": COMMIT,
        "diff": b"",
    }
    args.update(over)
    return start_run(runs_dir, **args)


def rewrite(folder: Path, change: Any) -> None:
    path = folder / "run.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    change(data)
    path.write_text(json.dumps(data), encoding="utf-8")


def test_record_round_trips_all_six_fields(tmp_path: Path) -> None:
    folder, written = make(tmp_path / "runs")
    read = read_run(folder)
    assert read == written
    assert (read.game, read.pack, read.map, read.seed) == (
        "mindustry",
        Distribution("bulwark-mindustry", "0.1.0"),
        "groundZero",
        42,
    )
    assert read.settings == {"steps_per_decision": 60, "name": "café ☃"}
    assert read.code.commit == COMMIT
    assert read.code.diff is None
    assert read.core == Distribution("bulwark-core", "0.1.0")


def test_file_layout_and_encoding(tmp_path: Path) -> None:
    folder, _ = make(tmp_path / "runs")
    assert sorted(p.name for p in folder.iterdir()) == ["run.json"]  # no tmp file, no code.diff
    raw = (folder / "run.json").read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf")
    assert b"\r" not in raw
    assert raw.endswith(b"\n")
    assert "café".encode() in raw  # UTF-8, not \u escapes
    data = json.loads(raw)
    assert data["format"] == "bulwark-run/2"
    assert data["run"] == RUN_ID == folder.name
    assert list(data) == [
        "format",
        "run",
        "game",
        "pack",
        "core",
        "map",
        "seed",
        "settings",
        "capabilities",
        "code",
    ]
    assert data["capabilities"] == {
        "can_pause": True,
        "fixed_step": False,
        "seeded": "unmeasured",
    }
    assert data["code"] == {"commit": COMMIT, "diff": None}


def test_record_settings_are_a_deep_copy(tmp_path: Path) -> None:
    settings: dict[str, Any] = {"agent": {"tags": ["a"]}}
    _, record = make(tmp_path, settings=settings)
    settings["agent"]["tags"].append("b")
    assert record.settings == {"agent": {"tags": ["a"]}}


def nested(levels: int) -> Any:
    deep: Any = []
    for _ in range(levels):
        deep = [deep]
    return deep


def test_deeply_nested_settings_are_kept(tmp_path: Path) -> None:
    folder, record = make(tmp_path, settings={"x": nested(700)})
    assert json.dumps(record.settings) == json.dumps({"x": nested(700)})
    assert (folder / "run.json").is_file()


def test_settings_nested_too_deeply_are_refused_with_the_whole_message(tmp_path: Path) -> None:
    with pytest.raises(RunRecordError) as caught:
        make(tmp_path / "runs", settings={"x": nested(100_000)})
    assert str(caught.value) == "settings nest too deeply, or hold themselves"
    assert not (tmp_path / "runs").exists()


class LockedDict(dict[str, Any]):
    """A dict JSON can write, holding an attribute that cannot be copied."""

    def __init__(self, *args: Any) -> None:
        super().__init__(*args)
        self.lock = threading.Lock()


def test_a_dict_subclass_becomes_a_plain_dict(tmp_path: Path) -> None:
    folder, record = make(tmp_path, settings={"agent": LockedDict({"a": 1})})
    assert type(record.settings["agent"]) is dict
    assert record.settings == {"agent": {"a": 1}}
    assert read_run(folder) == record


@pytest.mark.parametrize(
    "value",
    [threading.Lock(), MappingProxyType({}), (n for n in [1])],
    ids=["lock", "mappingproxy", "generator"],
)
def test_uncopyable_nested_settings_are_refused_and_leave_no_folder(
    tmp_path: Path, value: Any
) -> None:
    with pytest.raises(RunRecordError, match="which JSON cannot hold"):
        make(tmp_path / "runs", settings={"x": [value]})
    assert not (tmp_path / "runs").exists()


# ---- the adapter's capabilities, from version 2 ----


@pytest.mark.parametrize("can_pause", [True, False])
@pytest.mark.parametrize("fixed_step", [True, False])
@pytest.mark.parametrize("seeded", list(Seeded))
def test_capabilities_round_trip(
    tmp_path: Path, can_pause: bool, fixed_step: bool, seeded: Seeded
) -> None:
    capabilities = Capabilities(can_pause=can_pause, fixed_step=fixed_step, seeded=seeded)
    folder, written = make(tmp_path / "runs", capabilities=capabilities)
    assert json.loads((folder / "run.json").read_text("utf-8"))["capabilities"] == {
        "can_pause": can_pause,
        "fixed_step": fixed_step,
        "seeded": seeded.value,
    }
    read = read_run(folder)
    assert read == written
    assert read.capabilities == capabilities
    assert read.capabilities is not None
    assert type(read.capabilities.seeded) is Seeded


def test_writing_a_record_without_capabilities_says_what_is_wrong(tmp_path: Path) -> None:
    with pytest.raises(RunRecordError) as caught:
        make(tmp_path / "runs", capabilities=None)
    assert str(caught.value) == "capabilities must be a Capabilities, got NoneType"


def write_v1(runs_dir: Path) -> Path:
    folder = runs_dir / RUN_ID
    folder.mkdir(parents=True)
    (folder / "run.json").write_text(RECORD_V1, encoding="utf-8", newline="\n")
    return folder


def test_a_version_1_record_still_reads_and_has_no_capabilities(tmp_path: Path) -> None:
    folder = write_v1(tmp_path / "runs")
    record = read_run(folder)
    assert record == RunRecord(
        run=RUN_ID,
        game="mindustry",
        pack=Distribution("bulwark-mindustry", "0.1.0"),
        core=Distribution("bulwark-core", "0.1.0"),
        map="groundZero",
        seed=42,
        settings={"steps_per_decision": 60, "max_steps": 36000},
        capabilities=None,
        code=CodeRef(COMMIT, None),
    )
    assert list_runs(folder.parent) == ([record], [])
    assert (folder / "run.json").read_text(encoding="utf-8") == RECORD_V1


@pytest.mark.parametrize(
    "value", [None, {"can_pause": True, "fixed_step": True, "seeded": "yes"}], ids=["null", "full"]
)
def test_a_version_1_record_with_capabilities_is_refused(tmp_path: Path, value: Any) -> None:
    folder = write_v1(tmp_path / "runs")
    rewrite(folder, lambda d: d.update(capabilities=value))
    with pytest.raises(RunRecordError, match=r"unknown \['capabilities'\]"):
        read_run(folder)


def test_a_version_2_record_without_capabilities_is_refused(tmp_path: Path) -> None:
    folder, _ = make(tmp_path / "runs")
    rewrite(folder, lambda d: d.pop("capabilities"))
    with pytest.raises(RunRecordError) as caught:
        read_run(folder)
    assert str(caught.value) == (
        f"{folder / 'run.json'}: the record has missing fields ['capabilities'] and unknown []"
    )


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda d: d.update(capabilities=None), "capabilities must be an object"),
        (lambda d: d.update(capabilities=["can_pause"]), "capabilities must be an object"),
        (
            lambda d: d["capabilities"].pop("seeded"),
            "capabilities has missing fields ['seeded'] and unknown []",
        ),
        (
            lambda d: d["capabilities"].update(extra=True),
            "capabilities has missing fields [] and unknown ['extra']",
        ),
        (
            lambda d: d["capabilities"].update(can_pause=1),
            "capabilities: can_pause must be True or False, got 1",
        ),
        (
            lambda d: d["capabilities"].update(fixed_step="yes"),
            "capabilities: fixed_step must be True or False, got 'yes'",
        ),
        (
            lambda d: d["capabilities"].update(seeded="YES"),
            "capabilities: 'YES' is not a valid Seeded",
        ),
        (
            lambda d: d["capabilities"].update(seeded=True),
            "capabilities: True is not a valid Seeded",
        ),
        (
            lambda d: d["capabilities"].update(seeded=["yes"]),
            "capabilities: ['yes'] is not a valid Seeded",
        ),
    ],
)
def test_malformed_capabilities_are_refused(tmp_path: Path, change: Any, message: str) -> None:
    folder, _ = make(tmp_path / "runs")
    rewrite(folder, change)
    with pytest.raises(RunRecordError) as caught:
        read_run(folder)
    assert str(caught.value) == f"{folder / 'run.json'}: {message}"


def test_two_runs_get_separate_folders(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    a, _ = make(runs, run="20261128-213455-aaaaaa", seed=1)
    b, _ = make(runs, run="20261128-213455-bbbbbb", seed=2)
    assert a != b
    assert a.parent == b.parent == runs
    assert read_run(a).seed == 1
    assert read_run(b).seed == 2


def test_existing_folder_is_refused_and_left_untouched(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    folder, _ = make(runs)
    before = (folder / "run.json").read_bytes()
    with pytest.raises(RunFolderExistsError):
        make(runs, seed=7, diff=b"patch")
    assert (folder / "run.json").read_bytes() == before
    assert not (folder / "code.diff").exists()
    # An empty folder that already exists is refused too: no writing into an existing run.
    (runs / "20261128-213455-cccccc").mkdir()
    with pytest.raises(RunFolderExistsError):
        make(runs, run="20261128-213455-cccccc")
    assert list((runs / "20261128-213455-cccccc").iterdir()) == []


def test_runs_folder_is_created_when_missing(tmp_path: Path) -> None:
    folder, _ = make(tmp_path / "deep" / "runs")
    assert folder.is_dir()


@pytest.mark.parametrize("seed", [-1, MAX_SEED + 1, 2**64, True, 1.5, "7"])
def test_bad_seed_is_refused_and_creates_nothing(tmp_path: Path, seed: Any) -> None:
    runs = tmp_path / "runs"
    with pytest.raises(RunRecordError, match="seed"):
        make(runs, seed=seed)
    assert not runs.exists()


@pytest.mark.parametrize("seed", [0, MAX_SEED])
def test_seed_range_ends_are_accepted(tmp_path: Path, seed: int) -> None:
    folder, _ = make(tmp_path / "runs", seed=seed)
    assert read_run(folder).seed == seed


@pytest.mark.parametrize(
    "over",
    [
        {"run": "not-an-id"},
        {"run": "20261128-213455-3FA9C1"},
        {"run": "x20261128-213455-3fa9c1"},
        {"run": "20261128-213455-3fa9c1x"},
        {"commit": "abc"},
        {"commit": COMMIT.upper()},
        {"commit": COMMIT + "0"},
        {"game": ""},
        {"map": ""},
        {"pack": Distribution("", "1")},
        {"pack": Distribution("p", "")},
        {"core": Distribution("", "1")},
        {"core": Distribution("c", "")},
        {"settings": ["not", "an", "object"]},
        {"settings": {"x": float("nan")}},
        {"settings": {"x": object()}},
        {"capabilities": None},
        {"capabilities": {"can_pause": True, "fixed_step": True, "seeded": "yes"}},
    ],
)
def test_bad_values_are_refused_and_create_nothing(tmp_path: Path, over: dict[str, Any]) -> None:
    runs = tmp_path / "runs"
    with pytest.raises(RunRecordError):
        make(runs, **over)
    assert not runs.exists()


def test_diff_is_written_and_hashed(tmp_path: Path) -> None:
    patch = b"diff --git a/x b/x\n\x00binary\xff\n"
    folder, record = make(tmp_path / "runs", diff=patch)
    assert (folder / "code.diff").read_bytes() == patch
    digest = hashlib.sha256(patch).hexdigest()
    assert record.code.diff is not None
    assert (record.code.diff.path, record.code.diff.sha256) == ("code.diff", digest)
    assert json.loads((folder / "run.json").read_text("utf-8"))["code"]["diff"] == {
        "path": "code.diff",
        "sha256": digest,
    }
    assert read_run(folder) == record


def test_tampered_or_missing_diff_is_an_error(tmp_path: Path) -> None:
    folder, _ = make(tmp_path / "runs", diff=b"patch")
    (folder / "code.diff").write_bytes(b"patcH")
    with pytest.raises(RunRecordError, match="SHA-256"):
        read_run(folder)
    (folder / "code.diff").unlink()
    with pytest.raises(RunRecordError, match="missing"):
        read_run(folder)


@pytest.mark.parametrize(
    "fmt", ["bulwark-run/3", "bulwark-run/0", "bulwark-run/02", "bulwark-run/10", "bulwark-run"]
)
def test_unknown_version_is_refused_with_a_clear_message(tmp_path: Path, fmt: str) -> None:
    folder, _ = make(tmp_path / "runs")
    rewrite(folder, lambda d: d.update(format=fmt, brand_new_field=1))
    with pytest.raises(UnknownFormatError) as info:
        read_run(folder)
    message = str(info.value)
    assert str(folder / "run.json") in message
    assert repr(fmt) in message
    assert "This bulwark reads bulwark-run/1, bulwark-run/2." in message
    assert "Update bulwark" in message
    assert "unknown version" in message or fmt == "bulwark-run"


def test_unknown_version_message_names_a_new_version(tmp_path: Path) -> None:
    folder, _ = make(tmp_path / "runs")
    rewrite(folder, lambda d: d.update(format="bulwark-run/3"))
    with pytest.raises(UnknownFormatError, match="an unknown version"):
        read_run(folder)


@pytest.mark.parametrize("fmt", ["bulwark-events/1", "something", 1, ["bulwark-run/2"], None])
def test_foreign_format_is_refused(tmp_path: Path, fmt: Any) -> None:
    folder, _ = make(tmp_path / "runs")
    rewrite(folder, lambda d: d.update(format=fmt))
    with pytest.raises(UnknownFormatError, match="not a bulwark run record"):
        read_run(folder)


def test_missing_format_is_refused(tmp_path: Path) -> None:
    folder, _ = make(tmp_path / "runs")
    rewrite(folder, lambda d: d.pop("format"))
    with pytest.raises(UnknownFormatError):
        read_run(folder)


def test_reader_is_strict_about_fields(tmp_path: Path) -> None:
    mutations: list[Any] = [
        lambda d: d.update(extra=1),
        lambda d: d.pop("seed"),
        lambda d: d["pack"].update(extra=1),
        lambda d: d["pack"].pop("version"),
        lambda d: d["core"].pop("name"),
        lambda d: d["code"].update(extra=1),
        lambda d: d["code"].pop("diff"),
        lambda d: d.update(code="x"),
        lambda d: d.update(pack="x"),
        lambda d: d.update(seed=-5),
        lambda d: d.update(seed=2**53),
        lambda d: d.update(seed=True),
        lambda d: d.update(seed=1.0),
        lambda d: d.update(game=5),
        lambda d: d.update(settings=[]),
        lambda d: d["code"].update(commit="short"),
        lambda d: d["code"].update(diff={"path": "code.diff"}),
        lambda d: d["code"].update(diff={"path": "other", "sha256": "0" * 64}),
        lambda d: d["code"].update(diff={"path": "code.diff", "sha256": "xyz"}),
        lambda d: d["code"].update(diff="code.diff"),
        lambda d: d.update(run="20261128-213455-000000"),  # does not match the folder
    ]
    for index, change in enumerate(mutations):
        folder, _ = make(tmp_path / f"runs{index}")
        rewrite(folder, change)
        with pytest.raises(RunRecordError):
            read_run(folder)


def test_reader_refuses_bad_files(tmp_path: Path) -> None:
    for index, raw in enumerate(
        [b"{", b"[]", b"\xff\xfe", b'{"format": "bulwark-run/2", "seed": NaN}']
    ):
        folder, _ = make(tmp_path / f"runs{index}")
        (folder / "run.json").write_bytes(raw)
        with pytest.raises(RunRecordError):
            read_run(folder)


def test_read_run_without_record_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(RunRecordError, match="no run record"):
        read_run(tmp_path)


def test_list_runs_skips_folders_without_a_record_and_says_so(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    make(runs, run="20261128-213455-bbbbbb")
    make(runs, run="20261128-213455-aaaaaa")
    (runs / "not-a-run").mkdir()
    (runs / "stray.txt").write_text("x", encoding="utf-8")
    found, skipped = list_runs(runs)
    assert [r.run for r in found] == ["20261128-213455-aaaaaa", "20261128-213455-bbbbbb"]
    assert skipped == ["not-a-run"]
    assert list_runs(tmp_path / "missing") == ([], [])


def test_run_id_shape_and_utc(tmp_path: Path) -> None:
    pacific = timezone(timedelta(hours=-8))
    when = datetime(2026, 11, 28, 13, 34, 55, tzinfo=pacific)
    run_id = new_run_id(when)
    assert re.fullmatch(r"20261128-213455-[0-9a-f]{6}", run_id)
    assert re.fullmatch(r"\d{8}-\d{6}-[0-9a-f]{6}", new_run_id())
    ids = {new_run_id(when) for _ in range(50)}
    assert len(ids) > 1
    folder, _ = make(tmp_path / "runs", run=run_id)
    assert folder.name == run_id


def test_ids_sort_by_start_time() -> None:
    early = new_run_id(datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC))
    late = new_run_id(datetime(2026, 11, 28, 0, 0, 0, tzinfo=UTC))
    assert sorted([late, early]) == [early, late]


def test_written_record_is_frozen(tmp_path: Path) -> None:
    _, record = make(tmp_path / "runs")
    with pytest.raises(AttributeError):
        record.seed = 3  # type: ignore[misc]


def test_error_messages_say_what_is_wrong(tmp_path: Path) -> None:
    def failure(change: Any) -> str:
        folder, _ = make(tmp_path / f"r{len(list(tmp_path.iterdir()))}", diff=b"patch")
        rewrite(folder, change)
        with pytest.raises(RunRecordError) as info:
            read_run(folder)
        return str(info.value)

    assert "does not match folder" in failure(lambda d: d.update(run="20261128-213455-000000"))
    assert "is not YYYYMMDD-HHMMSS" in failure(lambda d: d.update(run="nope"))
    assert "pack must be an object" in failure(lambda d: d.update(pack=["name", "version"]))
    assert "has missing fields ['version'] and unknown ['x']" in failure(
        lambda d: d["pack"].update(x=1) or d["pack"].pop("version")
    )
    assert "diff must name code.diff and a SHA-256 of 64 hex digits" in failure(
        lambda d: d["code"]["diff"].update(path="other.diff")
    )
    assert "diff must name code.diff and a SHA-256 of 64 hex digits" in failure(
        lambda d: d["code"]["diff"].update(sha256=123)
    )
    assert "diff must name code.diff and a SHA-256 of 64 hex digits" in failure(
        lambda d: d["code"]["diff"].update(sha256="AB" * 32)
    )


def test_tampered_diff_message(tmp_path: Path) -> None:
    folder, _ = make(tmp_path / "runs", diff=b"patch")
    (folder / "code.diff").write_bytes(b"other")
    with pytest.raises(RunRecordError, match="SHA-256 does not match the run record"):
        read_run(folder)


def test_not_json_messages(tmp_path: Path) -> None:
    folder, _ = make(tmp_path / "runs")
    (folder / "run.json").write_bytes(b"{")
    with pytest.raises(RunRecordError, match="not valid JSON"):
        read_run(folder)
    for text in ("NaN", "Infinity", "-Infinity"):
        folder2, _ = make(tmp_path / f"runs-{text}", settings={"a": 1})
        raw = (folder2 / "run.json").read_text(encoding="utf-8").replace('"a": 1', f'"a": {text}')
        (folder2 / "run.json").write_text(raw, encoding="utf-8")
        with pytest.raises(RunRecordError, match="not valid JSON"):
            read_run(folder2)
