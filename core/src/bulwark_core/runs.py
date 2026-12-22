"""Run folders and run records (decisions 0004 and 0012).

Each run gets its own folder under `runs/`, named by the run id. The folder holds `run.json`, the
run record, and `code.diff` when the working tree had uncommitted changes. The event log is in
`bulwark_core.events`.

The writer writes version 2 of the record, which holds the adapter's capabilities, as decision
0012 sets. The reader reads version 1 too, which holds none.
"""

import hashlib
import importlib.metadata
import json
import math
import os
import re
import secrets
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

RUN_FORMAT_NAME = "bulwark-run"
KNOWN_RUN_VERSIONS = (1, 2)
RUN_VERSION = 2  # the version the writer writes
RUN_FORMAT = f"{RUN_FORMAT_NAME}/{RUN_VERSION}"
RECORD_FILE = "run.json"
DIFF_FILE = "code.diff"
MAX_SEED = 2**53 - 1

_RUN_ID = re.compile(r"[0-9]{8}-[0-9]{6}-[0-9a-f]{6}")
_COMMIT = re.compile(r"[0-9a-f]{40}")
_SHA256 = re.compile(r"[0-9a-f]{64}")
_FORMAT = re.compile(r"(?P<name>[^/]+)/(?P<version>[0-9]+)")

_FIELDS_V1 = {"format", "run", "game", "pack", "core", "map", "seed", "settings", "code"}
# Version 2 adds the adapter's capabilities (decision 0012).
_FIELDS = {1: _FIELDS_V1, 2: _FIELDS_V1 | {"capabilities"}}


class RunFolderExistsError(FileExistsError):
    """A run folder already exists. The writer never writes into an existing run."""


class RunRecordError(ValueError):
    """A run record is invalid, or a run.json file does not read as a known record."""


class UnknownFormatError(RunRecordError):
    """A run.json has a format value this reader does not know."""


@dataclass(frozen=True)
class Distribution:
    """The name and version of an installed distribution, such as a pack or the core."""

    name: str
    version: str


def installed_core() -> Distribution:
    """Return the name and version of the installed `bulwark-core` distribution.

    It reads the installed metadata each time it is called. Raises
    `importlib.metadata.PackageNotFoundError` when the core is not installed as a distribution.
    """
    dist = importlib.metadata.distribution("bulwark-core")
    return Distribution(dist.metadata["Name"], dist.version)


@dataclass(frozen=True)
class DiffRef:
    """Where the patch of uncommitted changes is, and its SHA-256."""

    path: str
    sha256: str


@dataclass(frozen=True)
class CodeRef:
    """The commit a run came from, and the patch of changes made since, if any."""

    commit: str
    diff: DiffRef | None


class Seeded(StrEnum):
    """Whether the same map, seed, settings and actions give the same run.

    YES and NO are both results of a measurement. A pack that has not measured reports UNMEASURED,
    never YES. Only YES lets a caller expect a repeat.
    """

    YES = "yes"
    NO = "no"
    UNMEASURED = "unmeasured"


def _check_bool(value: object, label: str) -> None:
    if not isinstance(value, bool):
        raise TypeError(f"{label} must be True or False, got {value!r}")


@dataclass(frozen=True)
class Capabilities:
    """What the game supports, so the caller picks the right way to run it.

    `can_pause`: the game waits between calls, so a step runs its count and then holds, unless
    the episode ends first.
    `fixed_step`: every step is the same length of game time.
    `seeded`: whether a seeded run repeats, as measured.
    """

    can_pause: bool
    fixed_step: bool
    seeded: Seeded

    def __post_init__(self) -> None:
        _check_bool(self.can_pause, "can_pause")
        _check_bool(self.fixed_step, "fixed_step")
        if not isinstance(self.seeded, Seeded):
            raise TypeError(f"seeded must be a Seeded value, got {self.seeded!r}")


@dataclass(frozen=True)
class RunRecord:
    """The six fields that make a run repeatable, the run id, the core's version and capabilities.

    `capabilities` is what the adapter reported before the run's `reset`. It is None only for a
    version 1 record, which does not say what the adapter could do.
    """

    run: str
    game: str
    pack: Distribution
    core: Distribution
    map: str
    seed: int
    settings: dict[str, Any]
    capabilities: Capabilities | None
    code: CodeRef


def new_run_id(now: datetime | None = None) -> str:
    """Return a run id: the UTC start time, a hyphen and 6 random lowercase hex digits."""
    moment = now if now is not None else datetime.now(UTC)
    stamp = moment.astimezone(UTC).strftime("%Y%m%d-%H%M%S")
    return f"{stamp}-{secrets.token_hex(3)}"


def start_run(
    runs_dir: Path,
    *,
    run: str,
    game: str,
    pack: Distribution,
    core: Distribution,
    map: str,
    seed: int,
    settings: Mapping[str, Any],
    capabilities: Capabilities,
    commit: str,
    diff: bytes,
) -> tuple[Path, RunRecord]:
    """Create the run folder, write `code.diff` if `diff` is not empty, then write `run.json`.

    `settings` may be any mapping, such as the read-only one an adapter's reset returns. The
    record holds its own deep copy of it, as plain JSON values, so a later change to a nested
    value does not reach it. `capabilities` is what the adapter reported before `reset`. Everything
    is checked before the folder is created, so a bad value leaves nothing behind. Raises
    RunFolderExistsError if the folder exists.
    """
    if not isinstance(settings, Mapping):
        raise RunRecordError("settings must be an object")
    diff_ref = DiffRef(DIFF_FILE, hashlib.sha256(diff).hexdigest()) if diff else None
    record = RunRecord(
        run=run,
        game=game,
        pack=pack,
        core=core,
        map=map,
        seed=seed,
        settings=dict(settings),
        capabilities=capabilities,
        code=CodeRef(commit=commit, diff=diff_ref),
    )
    text = _encode(record)  # validates the record, as passed
    # The checks refuse any value that would not read back the same, so this is a deep copy.
    record = replace(record, settings=json.loads(text)["settings"])
    runs_dir.mkdir(parents=True, exist_ok=True)
    folder = runs_dir / run
    try:
        folder.mkdir()
    except FileExistsError:
        raise RunFolderExistsError(f"run folder already exists: {folder}") from None
    if diff:
        (folder / DIFF_FILE).write_bytes(diff)
    tmp = folder / (RECORD_FILE + ".tmp")
    with tmp.open("wb") as handle:
        handle.write(text.encode("utf-8"))
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, folder / RECORD_FILE)
    return folder, record


def read_run(folder: Path) -> RunRecord:
    """Read and strictly check `run.json` in a run folder, and the patch if it names one."""
    path = folder / RECORD_FILE
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        raise RunRecordError(f"{path}: no run record") from None
    record = _decode(raw, path)
    if record.run != folder.name:
        raise RunRecordError(f"{path}: run id {record.run!r} does not match folder {folder.name!r}")
    if record.code.diff is not None:
        patch = folder / record.code.diff.path
        try:
            actual = hashlib.sha256(patch.read_bytes()).hexdigest()
        except FileNotFoundError:
            raise RunRecordError(f"{path}: {record.code.diff.path} is missing") from None
        if actual != record.code.diff.sha256:
            raise RunRecordError(f"{patch}: SHA-256 does not match the run record")
    return record


def list_runs(runs_dir: Path) -> tuple[list[RunRecord], list[str]]:
    """Return every run under `runs_dir` in id order, and the names of folders that are not runs.

    A folder with no `run.json` is not a run, so it is skipped and named in the second list.
    """
    runs: list[RunRecord] = []
    skipped: list[str] = []
    if not runs_dir.is_dir():
        return runs, skipped
    for folder in sorted(p for p in runs_dir.iterdir() if p.is_dir()):
        if (folder / RECORD_FILE).is_file():
            runs.append(read_run(folder))
        else:
            skipped.append(folder.name)
    return runs, skipped


def _check_text(value: object, label: str) -> None:
    if not isinstance(value, str) or not value:
        raise RunRecordError(f"{label} must be a non-empty string")


def _validate(record: RunRecord) -> None:
    if not isinstance(record.run, str) or not _RUN_ID.fullmatch(record.run):
        raise RunRecordError(f"run id {record.run!r} is not YYYYMMDD-HHMMSS-<6 hex digits>")
    _check_text(record.game, "game")
    _check_text(record.map, "map")
    for label, dist in (("pack", record.pack), ("core", record.core)):
        _check_text(dist.name, f"{label} name")
        _check_text(dist.version, f"{label} version")
    seed = record.seed
    if isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed <= MAX_SEED:
        raise RunRecordError(f"seed must be an integer from 0 to {MAX_SEED}, got {seed!r}")
    if not isinstance(record.settings, dict):
        raise RunRecordError("settings must be an object")
    if not isinstance(record.code.commit, str) or not _COMMIT.fullmatch(record.code.commit):
        raise RunRecordError("commit must be 40 lowercase hex digits")
    diff = record.code.diff
    if diff is not None and (
        diff.path != DIFF_FILE
        or not isinstance(diff.sha256, str)
        or not _SHA256.fullmatch(diff.sha256)
    ):
        raise RunRecordError(f"diff must name {DIFF_FILE} and a SHA-256 of 64 hex digits")


def _check_json(value: object, label: str) -> None:
    """Refuse what would not read back the same: non-string keys, non-finite numbers, bad text."""
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise RunRecordError(f"{label} has a key that is not a string: {key!r}")
            _check_json(key, label)
            _check_json(item, label)
    elif isinstance(value, list):
        for item in value:
            _check_json(item, label)
    elif isinstance(value, float):
        if not math.isfinite(value):
            raise RunRecordError(f"{label} holds a number that is not finite")
    elif isinstance(value, str):
        try:
            value.encode("utf-8")
        except UnicodeEncodeError:
            raise RunRecordError(f"{label} holds text that is not valid Unicode") from None
    elif value is not None and not isinstance(value, bool | int):
        raise RunRecordError(f"{label} holds a {type(value).__name__}, which JSON cannot hold")


def _check_values(record: RunRecord) -> None:
    """Check the free-form values, for the writer and the reader alike."""
    for label, text in (("game", record.game), ("map", record.map)):
        _check_json(text, label)
    for dist in (record.pack, record.core):
        _check_json([dist.name, dist.version], "pack or core")
    try:
        _check_json(record.settings, "settings")
    except RecursionError:
        raise RunRecordError("settings nest too deeply, or hold themselves") from None


def _encode(record: RunRecord) -> str:
    _validate(record)
    _check_values(record)
    capabilities = record.capabilities
    if not isinstance(capabilities, Capabilities):
        raise RunRecordError(
            f"capabilities must be a Capabilities, got {type(capabilities).__name__}"
        )
    diff = record.code.diff
    body = {
        "format": RUN_FORMAT,
        "run": record.run,
        "game": record.game,
        "pack": {"name": record.pack.name, "version": record.pack.version},
        "core": {"name": record.core.name, "version": record.core.version},
        "map": record.map,
        "seed": record.seed,
        "settings": record.settings,
        "capabilities": {
            "can_pause": capabilities.can_pause,
            "fixed_step": capabilities.fixed_step,
            "seeded": capabilities.seeded.value,
        },
        "code": {
            "commit": record.code.commit,
            "diff": None if diff is None else {"path": diff.path, "sha256": diff.sha256},
        },
    }
    try:
        return json.dumps(body, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    except (TypeError, ValueError) as error:
        raise RunRecordError(f"settings cannot be written as JSON: {error}") from None


def _reject_constant(name: str) -> Any:
    raise ValueError(f"{name} is not valid JSON")


def _parse_float(text: str) -> float:
    number = float(text)
    if not math.isfinite(number):
        raise ValueError(f"{text} is too large to read back")
    return number


def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate key {key!r}")
        result[key] = value
    return result


def _object(value: object, keys: set[str], label: str, path: Path) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise RunRecordError(f"{path}: {label} must be an object")
    found = set(value)
    if found != keys:
        missing = sorted(keys - found)
        extra = sorted(found - keys)
        raise RunRecordError(f"{path}: {label} has missing fields {missing} and unknown {extra}")
    return value


def _dist(value: object, label: str, path: Path) -> Distribution:
    data = _object(value, {"name", "version"}, label, path)
    return Distribution(data["name"], data["version"])


def _capabilities(value: object, path: Path) -> Capabilities:
    data = _object(value, {"can_pause", "fixed_step", "seeded"}, "capabilities", path)
    try:
        return Capabilities(data["can_pause"], data["fixed_step"], Seeded(data["seeded"]))
    except (TypeError, ValueError) as error:
        raise RunRecordError(f"{path}: capabilities: {error}") from None


def _check_format(value: object, path: Path) -> int:
    """Return the version a record's `format` names, or raise if this reader does not know it."""
    formats = {f"{RUN_FORMAT_NAME}/{v}": v for v in KNOWN_RUN_VERSIONS}
    version = formats.get(value) if isinstance(value, str) else None
    if version is not None:
        return version
    match = _FORMAT.fullmatch(value) if isinstance(value, str) else None
    known = ", ".join(formats)
    problem = (
        "an unknown version"
        if match and match["name"] == RUN_FORMAT_NAME
        else "not a bulwark run record"
    )
    raise UnknownFormatError(
        f"{path}: format {value!r} is {problem}. This bulwark reads {known}. "
        "Update bulwark to read it."
    )


def _decode(raw: bytes, path: Path) -> RunRecord:
    try:
        data = json.loads(
            raw.decode("utf-8"),
            parse_constant=_reject_constant,
            parse_float=_parse_float,
            object_pairs_hook=_no_duplicates,
        )
    except RecursionError:
        raise RunRecordError(f"{path}: nests too deeply to read") from None
    except ValueError as error:  # UnicodeDecodeError and JSONDecodeError are both ValueErrors
        raise RunRecordError(f"{path}: not valid JSON: {error}") from None
    if not isinstance(data, dict):
        raise RunRecordError(f"{path}: a run record must be a JSON object")
    # The format is checked first, so a newer file gets the update message, not a field error.
    version = _check_format(data.get("format"), path)
    top = _object(data, _FIELDS[version], "the record", path)
    code = _object(top["code"], {"commit", "diff"}, "code", path)
    diff = code["diff"]
    diff_ref = None
    if diff is not None:
        parts = _object(diff, {"path", "sha256"}, "code.diff", path)
        diff_ref = DiffRef(parts["path"], parts["sha256"])
    record = RunRecord(
        run=top["run"],
        game=top["game"],
        pack=_dist(top["pack"], "pack", path),
        core=_dist(top["core"], "core", path),
        map=top["map"],
        seed=top["seed"],
        settings=top["settings"],
        # A version 1 record does not hold them, and nothing is made up in their place.
        capabilities=_capabilities(top["capabilities"], path) if "capabilities" in top else None,
        code=CodeRef(commit=code["commit"], diff=diff_ref),
    )
    try:
        _validate(record)
        _check_values(record)
    except RunRecordError as error:
        raise RunRecordError(f"{path}: {error}") from None
    return record
