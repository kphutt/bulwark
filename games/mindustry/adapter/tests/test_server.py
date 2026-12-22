"""Unit tests for the server launcher. None of them downloads anything or starts a server."""

import hashlib
import re
import threading
from pathlib import Path

import pytest
from filelock import FileLock, Timeout

from bulwark_mindustry import server

GOOD_BYTES = b"the pinned server jar"
GOOD_SHA256 = hashlib.sha256(GOOD_BYTES).hexdigest()


class FakeFetch:
    """A stand-in download that writes set bytes and records each URL it was asked for."""

    def __init__(self, data: bytes) -> None:
        self.data = data
        self.calls: list[str] = []

    def __call__(self, url: str, dest: Path) -> None:
        self.calls.append(url)
        dest.write_bytes(self.data)


def files_left(folder: Path) -> list[str]:
    """The names in a folder, without the lock file, which a download may leave behind."""
    return sorted(
        path.name
        for path in folder.iterdir()
        if not path.name.endswith(server.DOWNLOAD_LOCK_SUFFIX)
    )


def test_downloads_and_keeps_a_matching_jar(tmp_path: Path) -> None:
    fetch = FakeFetch(GOOD_BYTES)
    jar = server.ensure_server_jar(
        tmp_path, version="v1", url="https://example.test/s.jar", sha256=GOOD_SHA256, fetch=fetch
    )
    assert jar == tmp_path / "server-v1.jar"
    assert jar.read_bytes() == GOOD_BYTES
    assert fetch.calls == ["https://example.test/s.jar"]
    assert files_left(tmp_path) == ["server-v1.jar"]


def test_refuses_a_downloaded_jar_whose_hash_does_not_match(tmp_path: Path) -> None:
    with pytest.raises(server.ServerJarMismatchError, match="Refusing to run it"):
        server.ensure_server_jar(
            tmp_path,
            version="v1",
            url="https://example.test/s.jar",
            sha256=GOOD_SHA256,
            fetch=FakeFetch(b"a tampered server jar"),
        )
    # Neither the bad download nor its partial file is left for a later start to pick up.
    assert files_left(tmp_path) == []


def test_refuses_a_cached_jar_whose_hash_does_not_match(tmp_path: Path) -> None:
    cached = tmp_path / "server-v1.jar"
    cached.write_bytes(b"a jar changed after it was downloaded")
    fetch = FakeFetch(GOOD_BYTES)
    with pytest.raises(server.ServerJarMismatchError, match=r"Delete .* to download it again"):
        server.ensure_server_jar(
            tmp_path,
            version="v1",
            url="https://example.test/s.jar",
            sha256=GOOD_SHA256,
            fetch=fetch,
        )
    assert fetch.calls == []


def test_reuses_a_cached_jar_that_matches(tmp_path: Path) -> None:
    (tmp_path / "server-v1.jar").write_bytes(GOOD_BYTES)
    fetch = FakeFetch(b"never written")
    jar = server.ensure_server_jar(
        tmp_path, version="v1", url="https://example.test/s.jar", sha256=GOOD_SHA256, fetch=fetch
    )
    assert jar.read_bytes() == GOOD_BYTES
    assert fetch.calls == []


def test_a_cached_jar_needs_no_lock(tmp_path: Path) -> None:
    jar = tmp_path / "server-v1.jar"
    jar.write_bytes(GOOD_BYTES)
    held = FileLock(tmp_path / ("server-v1.jar" + server.DOWNLOAD_LOCK_SUFFIX))
    with held:
        found = server.ensure_server_jar(
            tmp_path,
            version="v1",
            url="https://example.test/s.jar",
            sha256=GOOD_SHA256,
            fetch=FakeFetch(b"never written"),
            lock_timeout=0,
        )
    assert found == jar


def test_gives_up_when_another_run_holds_the_lock_too_long(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fetch = FakeFetch(GOOD_BYTES)
    lock_file = tmp_path / ("server-v1.jar" + server.DOWNLOAD_LOCK_SUFFIX)
    with (
        FileLock(lock_file),
        pytest.raises(server.LauncherError, match=r"held .* for 0\.5 seconds") as caught,
    ):
        server.ensure_server_jar(
            tmp_path,
            version="v1",
            url="https://example.test/s.jar",
            sha256=GOOD_SHA256,
            fetch=fetch,
            lock_timeout=0.5,
        )
    assert str(lock_file) in str(caught.value)
    assert "server-v1.jar" in str(caught.value)
    assert fetch.calls == []
    assert "Another run is downloading server-v1.jar. Waiting for it to finish." in (
        capsys.readouterr().out
    )
    assert files_left(tmp_path) == []


def test_the_lock_is_free_again_after_a_failed_download(tmp_path: Path) -> None:
    def fail(url: str, dest: Path) -> None:
        raise OSError("connection reset")

    with pytest.raises(OSError, match="connection reset"):
        server.ensure_server_jar(
            tmp_path, version="v1", url="https://example.test/s.jar", sha256=GOOD_SHA256, fetch=fail
        )
    with FileLock(tmp_path / ("server-v1.jar" + server.DOWNLOAD_LOCK_SUFFIX)).acquire(timeout=0):
        pass


class SpyLock:
    """A stand-in FileLock that records each call. Each acquire gets the next scripted outcome."""

    def __init__(self, outcomes: list[bool]) -> None:
        self.outcomes = outcomes
        self.lock_file = ""
        self.timeouts: list[float] = []
        self.released = 0

    def __call__(self, path: Path) -> "SpyLock":
        self.lock_file = str(path)
        return self

    def acquire(self, timeout: float) -> None:
        self.timeouts.append(timeout)
        if not self.outcomes.pop(0):
            raise Timeout(self.lock_file)

    def release(self) -> None:
        self.released += 1


def test_the_lock_and_the_partial_download_have_fixed_names(tmp_path: Path) -> None:
    seen: list[tuple[str, bool]] = []

    def fetch(url: str, dest: Path) -> None:
        seen.append((dest.name, (tmp_path / "server-v1.jar.lock").exists()))
        dest.write_bytes(GOOD_BYTES)

    server.ensure_server_jar(
        tmp_path, version="v1", url="https://example.test/s.jar", sha256=GOOD_SHA256, fetch=fetch
    )
    assert seen == [("server-v1.jar.part", True)]
    assert server.DOWNLOAD_LOCK_SUFFIX == ".lock"


def test_the_first_try_for_the_lock_does_not_wait_and_the_lock_is_released(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    spy = SpyLock([True])
    monkeypatch.setattr(server, "FileLock", spy)
    server.ensure_server_jar(
        tmp_path,
        version="v1",
        url="https://example.test/s.jar",
        sha256=GOOD_SHA256,
        fetch=FakeFetch(GOOD_BYTES),
    )
    assert spy.timeouts == [0]
    assert spy.lock_file == str(tmp_path / "server-v1.jar.lock")
    assert spy.released == 1


def test_the_lock_is_released_after_a_failed_download(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(url: str, dest: Path) -> None:
        raise OSError("connection reset")

    spy = SpyLock([True])
    monkeypatch.setattr(server, "FileLock", spy)
    with pytest.raises(OSError, match="connection reset"):
        server.ensure_server_jar(
            tmp_path, version="v1", url="https://example.test/s.jar", sha256=GOOD_SHA256, fetch=fail
        )
    assert spy.released == 1


def test_the_default_wait_is_600_seconds_and_the_error_says_it_all(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    spy = SpyLock([False, False])
    monkeypatch.setattr(server, "FileLock", spy)
    fetch = FakeFetch(GOOD_BYTES)
    with pytest.raises(server.LauncherError) as caught:
        server.ensure_server_jar(
            tmp_path,
            version="v1",
            url="https://example.test/s.jar",
            sha256=GOOD_SHA256,
            fetch=fetch,
        )
    assert spy.timeouts == [0, 600]
    assert server.DOWNLOAD_LOCK_TIMEOUT_SECONDS == 600
    assert str(caught.value) == (
        f"another run has held {tmp_path / 'server-v1.jar.lock'} for 600 seconds, downloading "
        "server-v1.jar. Wait for it to finish, or stop it, then start again."
    )
    assert fetch.calls == []


def test_messages_are_flushed_at_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    printed: list[tuple[tuple[object, ...], dict[str, object]]] = []
    monkeypatch.setattr(
        server, "print", lambda *args, **kwargs: printed.append((args, kwargs)), raising=False
    )
    monkeypatch.setattr(server, "FileLock", SpyLock([False, True]))
    server.ensure_server_jar(
        tmp_path,
        version="v1",
        url="https://example.test/s.jar",
        sha256=GOOD_SHA256,
        fetch=FakeFetch(GOOD_BYTES),
    )
    assert printed == [
        (("Another run is downloading server-v1.jar. Waiting for it to finish.",), {"flush": True}),
        (
            ("Downloading the Mindustry v1 server from https://example.test/s.jar",),
            {"flush": True},
        ),
    ]


def test_a_cached_jar_refusal_says_what_to_delete(tmp_path: Path) -> None:
    cached = tmp_path / "server-v1.jar"
    cached.write_bytes(b"changed")
    actual = hashlib.sha256(b"changed").hexdigest()
    with pytest.raises(server.ServerJarMismatchError) as caught:
        server.ensure_server_jar(
            tmp_path,
            version="v1",
            url="https://example.test/s.jar",
            sha256=GOOD_SHA256,
            fetch=FakeFetch(GOOD_BYTES),
        )
    assert str(caught.value) == (
        f"{cached} has SHA-256 {actual}, but the pinned SHA-256 is {GOOD_SHA256}. "
        f"Refusing to run it. Delete {cached} to download it again."
    )


class TwoRuns:
    """Starts a first run and a second run together, and keeps them in step with events.

    The first run is held inside its download. The second run starts once the first is there, and
    the first goes on only after the second has said something: it is either waiting for the lock
    or, in code with no lock, starting its own download.
    """

    def __init__(self, tmp_path: Path, first_fetch_ends: str) -> None:
        self.tmp_path = tmp_path
        self.first_fetch_ends = first_fetch_ends
        self.first_is_downloading = threading.Event()
        self.second_has_spoken = threading.Event()
        self.fetch_calls: list[str] = []
        self.said_by_second: list[str] = []
        self.results: dict[str, Path | BaseException] = {}

    def say(self, *args: object, **kwargs: object) -> None:
        if threading.current_thread().name == "second":
            self.said_by_second.append(" ".join(str(arg) for arg in args))
            self.second_has_spoken.set()

    def fetch(self, url: str, dest: Path) -> None:
        name = threading.current_thread().name
        self.fetch_calls.append(name)
        if name == "first":
            self.first_is_downloading.set()
            assert self.second_has_spoken.wait(timeout=30)
            if self.first_fetch_ends == "fails":
                raise OSError("connection reset")
        dest.write_bytes(GOOD_BYTES)

    def run(self) -> None:
        name = threading.current_thread().name
        try:
            self.results[name] = server.ensure_server_jar(
                self.tmp_path,
                version="v1",
                url="https://example.test/s.jar",
                sha256=GOOD_SHA256,
                fetch=self.fetch,
                lock_timeout=5,
            )
        except BaseException as error:
            self.results[name] = error

    def go(self) -> None:
        first = threading.Thread(target=self.run, name="first", daemon=True)
        second = threading.Thread(target=self.run, name="second", daemon=True)
        first.start()
        assert self.first_is_downloading.wait(timeout=30)
        second.start()
        first.join(timeout=30)
        second.join(timeout=30)
        assert not first.is_alive()
        assert not second.is_alive()


def test_two_runs_that_start_together_download_the_jar_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runs = TwoRuns(tmp_path, first_fetch_ends="works")
    monkeypatch.setattr(server, "print", runs.say, raising=False)
    runs.go()
    jar = tmp_path / "server-v1.jar"
    assert runs.results == {"first": jar, "second": jar}
    assert runs.fetch_calls == ["first"]
    assert sha256_hex(jar) == GOOD_SHA256
    assert files_left(tmp_path) == ["server-v1.jar"]
    assert len(runs.said_by_second) == 1
    assert "Waiting for it to finish" in runs.said_by_second[0]


def test_a_waiting_run_takes_over_when_the_first_download_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runs = TwoRuns(tmp_path, first_fetch_ends="fails")
    monkeypatch.setattr(server, "print", runs.say, raising=False)
    runs.go()
    jar = tmp_path / "server-v1.jar"
    first_result = runs.results["first"]
    assert isinstance(first_result, OSError)
    assert runs.results["second"] == jar
    assert runs.fetch_calls == ["first", "second"]
    assert sha256_hex(jar) == GOOD_SHA256
    assert files_left(tmp_path) == ["server-v1.jar"]
    assert any("Downloading" in line for line in runs.said_by_second)


def sha256_hex(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_refuses_a_jar_that_appeared_while_waiting_if_it_does_not_match(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    jar = tmp_path / "server-v1.jar"
    waiting = threading.Event()
    monkeypatch.setattr(server, "print", lambda *args, **kwargs: waiting.set(), raising=False)
    outcome: list[BaseException] = []

    def waiter() -> None:
        try:
            server.ensure_server_jar(
                tmp_path,
                version="v1",
                url="https://example.test/s.jar",
                sha256=GOOD_SHA256,
                fetch=FakeFetch(GOOD_BYTES),
            )
        except BaseException as error:
            outcome.append(error)

    thread = threading.Thread(target=waiter, daemon=True)
    with FileLock(tmp_path / ("server-v1.jar" + server.DOWNLOAD_LOCK_SUFFIX)):
        thread.start()
        assert waiting.wait(timeout=30)
        jar.write_bytes(b"not the pinned jar")
    thread.join(timeout=30)
    assert not thread.is_alive()
    assert len(outcome) == 1
    assert isinstance(outcome[0], server.ServerJarMismatchError)
    assert "to download it again" in str(outcome[0])


def test_check_jar_accepts_an_uppercase_pin(tmp_path: Path) -> None:
    jar = tmp_path / "s.jar"
    jar.write_bytes(GOOD_BYTES)
    server.check_jar(jar, GOOD_SHA256.upper())


def test_download_refuses_a_plain_http_url(tmp_path: Path) -> None:
    with pytest.raises(server.LauncherError, match="only https"):
        server.download("http://example.test/s.jar", tmp_path / "s.jar")


def test_pinned_hash_is_a_sha256() -> None:
    assert re.fullmatch(r"[0-9a-f]{64}", server.SERVER_JAR_SHA256)


def test_launcher_and_plugin_pin_the_same_mindustry_version() -> None:
    properties = (server.PLUGIN_DIR / "gradle.properties").read_text(encoding="utf-8")
    match = re.search(r"^mindustryVersion=(\S+)$", properties, re.MULTILINE)
    assert match is not None, "gradle.properties has no mindustryVersion line"
    assert match.group(1) == server.MINDUSTRY_VERSION
    assert server.MINDUSTRY_VERSION in server.SERVER_JAR_URL


def test_launcher_and_plugin_agree_on_the_load_line() -> None:
    plugin_source = server.PLUGIN_DIR / "src/main/java/bulwark/mindustry/BulwarkPlugin.java"
    assert f'LOAD_LINE = "{server.PLUGIN_LOAD_LINE}"' in plugin_source.read_text(encoding="utf-8")


def test_install_plugin_copies_into_config_mods(tmp_path: Path) -> None:
    plugin_jar = tmp_path / "bulwark-plugin.jar"
    plugin_jar.write_bytes(b"plugin")
    installed = server.install_plugin(plugin_jar, tmp_path / "server")
    assert installed == tmp_path / "server" / "config" / "mods" / "bulwark-plugin.jar"
    assert installed.read_bytes() == b"plugin"


def test_server_command_hosts_the_map_with_underscores() -> None:
    command = server.server_command("java", Path("s.jar"), "Ancient Caldera", "survival")
    assert command[-1].endswith(",host Ancient_Caldera survival")


def test_server_command_without_a_port_resets_the_saved_one_to_6567() -> None:
    # The server saves the port it was last given, so a launch with no port must set it back.
    command = server.server_command("java", Path("s.jar"), "Fork", "survival")
    assert command == ["java", "-jar", "s.jar", "config port 6567,host Fork survival"]


def test_server_command_sets_the_game_port_before_hosting() -> None:
    command = server.server_command("java", Path("s.jar"), "Fork", "survival", game_port=6711)
    assert command == ["java", "-jar", "s.jar", "config port 6711,host Fork survival"]


def test_find_java_explains_a_missing_jdk(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("shutil.which", lambda _name: None)
    with pytest.raises(server.LauncherError, match="mise install"):
        server.find_java()


def test_main_reports_a_refused_jar_without_starting_a_server(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def refuse(map_name: str, mode: str) -> list[str]:
        raise server.ServerJarMismatchError("bad hash. Refusing to run it.")

    def no_server(*args: object, **kwargs: object) -> None:
        raise AssertionError("the server must not start")

    monkeypatch.setattr(server, "prepare", refuse)
    monkeypatch.setattr("subprocess.Popen", no_server)
    assert server.main([]) == 1
    assert "Refusing to run it" in capsys.readouterr().err


def test_prepare_stops_when_the_plugin_build_is_missing(tmp_path: Path) -> None:
    with pytest.raises(server.LauncherError, match="plugin's build is not at"):
        server.prepare(server_dir=tmp_path / "server", plugin_dir=tmp_path / "plugin")
    assert not (tmp_path / "server").exists()


def test_prepare_passes_the_game_port_to_the_server_command(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    plugin_dir = tmp_path / "plugin"
    plugin_dir.mkdir()
    (plugin_dir / "settings.gradle").write_text("", encoding="utf-8")
    plugin_jar = tmp_path / "bulwark-plugin.jar"
    plugin_jar.write_bytes(b"plugin")
    monkeypatch.setattr(server, "find_java", lambda: "java")
    monkeypatch.setattr(server, "ensure_server_jar", lambda server_dir: Path("s.jar"))
    monkeypatch.setattr(server, "build_plugin", lambda java, plugin_dir: plugin_jar)
    command = server.prepare(server_dir=tmp_path / "server", plugin_dir=plugin_dir, game_port=6711)
    assert command[-1] == "config port 6711,host Fork survival"


def _plugin_folder(tmp_path: Path) -> Path:
    plugin_dir = tmp_path / "plugin"
    plugin_dir.mkdir()
    (plugin_dir / "settings.gradle").write_text("", encoding="utf-8")
    return plugin_dir


def test_prepare_installs_the_given_jar_without_building(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def no_build(java: str, plugin_dir: Path) -> Path:
        raise AssertionError("a given jar must not be built again")

    given = tmp_path / "given" / "bulwark-plugin.jar"
    given.parent.mkdir()
    given.write_bytes(b"given")
    monkeypatch.setattr(server, "find_java", lambda: "java")
    monkeypatch.setattr(server, "ensure_server_jar", lambda server_dir: Path("s.jar"))
    monkeypatch.setattr(server, "build_plugin", no_build)
    server.prepare(
        server_dir=tmp_path / "server", plugin_dir=_plugin_folder(tmp_path), plugin_jar=given
    )
    installed = tmp_path / "server" / "config" / "mods" / "bulwark-plugin.jar"
    assert installed.read_bytes() == b"given"


def test_prepare_builds_the_plugin_when_no_jar_is_given(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    built = tmp_path / "built" / "bulwark-plugin.jar"
    built.parent.mkdir()
    built.write_bytes(b"built")
    builds: list[Path] = []

    def build(java: str, plugin_dir: Path) -> Path:
        builds.append(plugin_dir)
        return built

    plugin_dir = _plugin_folder(tmp_path)
    monkeypatch.setattr(server, "find_java", lambda: "java")
    monkeypatch.setattr(server, "ensure_server_jar", lambda server_dir: Path("s.jar"))
    monkeypatch.setattr(server, "build_plugin", build)
    server.prepare(server_dir=tmp_path / "server", plugin_dir=plugin_dir)
    assert builds == [plugin_dir]
    installed = tmp_path / "server" / "config" / "mods" / "bulwark-plugin.jar"
    assert installed.read_bytes() == b"built"


def test_plugin_dir_points_at_the_plugin_build() -> None:
    assert (server.PLUGIN_DIR / "settings.gradle").is_file()
