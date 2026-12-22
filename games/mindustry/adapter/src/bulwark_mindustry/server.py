"""Start a headless Mindustry server with the bulwark plugin installed.

Run it from anywhere in the repo, with the pinned JDK on PATH (`mise install`, then run it in a
mise-activated shell or through `mise exec --`):

    python -m bulwark_mindustry.server

The launcher takes four steps.

1. It downloads the headless server jar for MINDUSTRY_VERSION from Mindustry's GitHub releases
   into games/mindustry/server/, which git ignores. It checks the jar against SERVER_JAR_SHA256
   and refuses to run it on a mismatch. A jar already there is checked again on every start.
   Two runs that start together download it once.
2. It builds the plugin with the Gradle wrapper in games/mindustry/plugin/.
3. It copies the plugin jar into the server's config/mods/ folder.
4. It starts the server and hosts a built-in map. The server reads commands from this terminal.
   Type `exit` to stop it. The launcher exits with the server's exit code.

To bump Mindustry, change MINDUSTRY_VERSION and SERVER_JAR_SHA256 here and mindustryVersion in
games/mindustry/plugin/gradle.properties, to a release at least 7 days old. A unit test checks that
the two versions match.
"""

from __future__ import annotations

import argparse
import hashlib
import shutil
import subprocess
import sys
import urllib.request
from collections.abc import Callable, Sequence
from pathlib import Path

from filelock import FileLock, Timeout

MINDUSTRY_VERSION = "v160.8"
"""The Mindustry release the server runs and the plugin compiles against."""

SERVER_JAR_SHA256 = "faeaf247a8b622de940181a96cb21cb20692d3c3da4e8ac3f79cb4af5059aa6c"
"""SHA-256 of server-release.jar on the MINDUSTRY_VERSION release."""

SERVER_JAR_URL = (
    f"https://github.com/Anuken/Mindustry/releases/download/{MINDUSTRY_VERSION}/server-release.jar"
)

PLUGIN_LOAD_LINE = "bulwark plugin loaded"
"""The line the plugin logs once the server loads it. It must match BulwarkPlugin.LOAD_LINE."""

DEFAULT_MAP = "Fork"
"""A map that ships inside the server jar, so the launcher needs no map file."""

DEFAULT_MODE = "survival"

DEFAULT_GAME_PORT = 6567
"""Mindustry's own default game port. The launcher sets it on every start, since the server saves
the port it was last given."""

PACK_DIR = Path(__file__).resolve().parents[3]
"""games/mindustry/, found from this file's place in the repo."""

PLUGIN_DIR = PACK_DIR / "plugin"
SERVER_DIR = PACK_DIR / "server"

DOWNLOAD_TIMEOUT_SECONDS = 60
_CHUNK_BYTES = 1 << 20

DOWNLOAD_LOCK_SUFFIX = ".lock"
"""Added to the jar's name to get the lock file that one download holds at a time."""

DOWNLOAD_LOCK_TIMEOUT_SECONDS = 600
"""How long a run waits for another run's download before it gives up."""

Fetch = Callable[[str, Path], None]
"""Downloads a URL to a file. Tests pass a stand-in, so they never touch the network."""


class LauncherError(Exception):
    """A step failed, and the launcher stops with this message instead of a traceback."""


class ServerJarMismatchError(LauncherError):
    """The server jar's SHA-256 is not the pinned one, so the launcher refuses to run it."""


def sha256_of(path: Path) -> str:
    """Return the SHA-256 of a file as lowercase hex."""
    digest = hashlib.sha256()
    with path.open("rb") as file:
        while chunk := file.read(_CHUNK_BYTES):
            digest.update(chunk)
    return digest.hexdigest()


def check_jar(path: Path, expected_sha256: str) -> None:
    """Raise ServerJarMismatchError unless the file's SHA-256 is the expected one."""
    actual = sha256_of(path)
    if actual != expected_sha256.lower():
        raise ServerJarMismatchError(
            f"{path} has SHA-256 {actual}, but the pinned SHA-256 is {expected_sha256}. "
            "Refusing to run it."
        )


def download(url: str, dest: Path) -> None:
    """Download an https URL to a file."""
    if not url.startswith("https://"):
        raise LauncherError(f"refusing to download {url}: only https URLs are allowed")
    with (
        urllib.request.urlopen(url, timeout=DOWNLOAD_TIMEOUT_SECONDS) as response,  # noqa: S310
        dest.open("wb") as file,
    ):
        shutil.copyfileobj(response, file, _CHUNK_BYTES)


def _check_existing_jar(jar: Path, sha256: str) -> Path:
    """Return a jar that is already there, or refuse it if its SHA-256 is not the pinned one."""
    try:
        check_jar(jar, sha256)
    except ServerJarMismatchError as error:
        raise ServerJarMismatchError(f"{error} Delete {jar} to download it again.") from None
    return jar


def _take_download_lock(lock: FileLock, jar: Path, timeout: float) -> None:
    """Take the download lock. If another run holds it, say so, then wait up to `timeout` seconds.

    The operating system frees a lock when its process ends, even by a crash, so a held lock
    always belongs to a live run.
    """
    try:
        lock.acquire(timeout=0)
        return
    except Timeout:
        print(f"Another run is downloading {jar.name}. Waiting for it to finish.", flush=True)
    try:
        lock.acquire(timeout=timeout)
    except Timeout:
        raise LauncherError(
            f"another run has held {lock.lock_file} for {timeout:g} seconds, downloading "
            f"{jar.name}. Wait for it to finish, or stop it, then start again."
        ) from None


def ensure_server_jar(
    server_dir: Path,
    *,
    version: str = MINDUSTRY_VERSION,
    url: str = SERVER_JAR_URL,
    sha256: str = SERVER_JAR_SHA256,
    fetch: Fetch = download,
    lock_timeout: float = DOWNLOAD_LOCK_TIMEOUT_SECONDS,
) -> Path:
    """Return the path of a server jar that matches the pinned SHA-256, downloading it if needed.

    A jar that is already there is checked again, so a changed file is refused, not run. A
    downloaded jar is kept only if it matches. Otherwise it is deleted and the launcher refuses.

    Two runs that start together download the jar once. A jar only appears by a rename of a
    finished, checked download, so a jar that is already there needs no lock, and a read-only
    folder that holds one still works. Without a jar, a run takes a lock file beside it and looks
    again: a run that waited finds the finished jar. If the download of the run that held the lock
    failed, the next run in line downloads it.
    """
    server_dir.mkdir(parents=True, exist_ok=True)
    jar = server_dir / f"server-{version}.jar"
    if jar.exists():
        return _check_existing_jar(jar, sha256)

    lock = FileLock(jar.with_name(jar.name + DOWNLOAD_LOCK_SUFFIX))
    _take_download_lock(lock, jar, lock_timeout)
    try:
        if jar.exists():
            return _check_existing_jar(jar, sha256)
        partial = jar.with_name(jar.name + ".part")
        print(f"Downloading the Mindustry {version} server from {url}", flush=True)
        try:
            fetch(url, partial)
            check_jar(partial, sha256)
        except BaseException:
            partial.unlink(missing_ok=True)
            raise
        partial.replace(jar)
        return jar
    finally:
        lock.release()


def find_java() -> str:
    """Return the java command on PATH, or stop with a hint about the pinned JDK."""
    java = shutil.which("java")
    if java is None:
        raise LauncherError(
            "java is not on PATH. Run `mise install` in the repo, then run the launcher in a "
            "mise-activated shell or through `mise exec -- python -m bulwark_mindustry.server`."
        )
    return java


def build_plugin(java: str, plugin_dir: Path = PLUGIN_DIR) -> Path:
    """Build the plugin jar with the Gradle wrapper, and return its path.

    The wrapper jar is run with java directly, which is what gradlew and gradlew.bat do, so one
    command works on every OS. `--no-daemon` stops Gradle once the build ends, so the launcher
    leaves no Gradle process running after the server stops.
    """
    wrapper = plugin_dir / "gradle" / "wrapper" / "gradle-wrapper.jar"
    command = [java, "-Xmx64m", "-Xms64m", "-jar", str(wrapper), "--no-daemon", "--quiet", "jar"]
    print("Building the plugin with the Gradle wrapper", flush=True)
    result = subprocess.run(command, cwd=plugin_dir, check=False)  # noqa: S603
    if result.returncode != 0:
        raise LauncherError(f"the plugin build failed with exit code {result.returncode}")
    plugin_jar = plugin_dir / "build" / "libs" / "bulwark-plugin.jar"
    if not plugin_jar.is_file():
        raise LauncherError(f"the plugin build finished, but {plugin_jar} is missing")
    return plugin_jar


def install_plugin(plugin_jar: Path, server_dir: Path) -> Path:
    """Copy the plugin jar into the server's config/mods/ folder, and return the copy's path."""
    mods = server_dir / "config" / "mods"
    mods.mkdir(parents=True, exist_ok=True)
    installed = mods / plugin_jar.name
    shutil.copyfile(plugin_jar, installed)
    return installed


def server_command(
    java: str, server_jar: Path, map_name: str, mode: str, game_port: int = DEFAULT_GAME_PORT
) -> list[str]:
    """Return the command that starts the server and hosts a map.

    The server runs its arguments as start-up commands, split at commas. A map name with spaces
    takes underscores. The server first runs its own `config port` command, so the map is hosted
    on game_port. The command always sends it, because the server saves the port in its settings
    file: a launch without it would reuse the port an earlier launch set.
    """
    host = f"host {map_name.replace(' ', '_')} {mode}"
    return [java, "-jar", str(server_jar), f"config port {game_port},{host}"]


def prepare(
    map_name: str = DEFAULT_MAP,
    mode: str = DEFAULT_MODE,
    server_dir: Path = SERVER_DIR,
    plugin_dir: Path = PLUGIN_DIR,
    game_port: int = DEFAULT_GAME_PORT,
    plugin_jar: Path | None = None,
) -> list[str]:
    """Get the server jar, install the plugin, and return the command to start it.

    The plugin jar is built with the Gradle wrapper, unless the caller passes one it built already
    as plugin_jar, which is installed as it is. A test session builds once and passes the same jar
    to every server it starts.

    The command must run with server_dir as its working folder, since the server keeps its
    config/ folder beside the working folder.
    """
    if not (plugin_dir / "settings.gradle").is_file():
        raise LauncherError(
            f"the plugin's build is not at {plugin_dir}. Run the launcher from a clone of the "
            "repo, with the workspace installed by `uv sync`."
        )
    java = find_java()
    server_jar = ensure_server_jar(server_dir)
    if plugin_jar is None:
        plugin_jar = build_plugin(java, plugin_dir)
    install_plugin(plugin_jar, server_dir)
    return server_command(java, server_jar, map_name, mode, game_port)


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m bulwark_mindustry.server",
        description="Start a headless Mindustry server with the bulwark plugin installed.",
    )
    parser.add_argument("--map", default=DEFAULT_MAP, help="a built-in map (default: %(default)s)")
    parser.add_argument(
        "--mode", default=DEFAULT_MODE, help="a Mindustry game mode (default: %(default)s)"
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        command = prepare(args.map, args.mode)
    except LauncherError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1

    print(f"Starting the server in {SERVER_DIR}. Type `exit` to stop it.", flush=True)
    server = subprocess.Popen(command, cwd=SERVER_DIR)  # noqa: S603
    while True:
        try:
            return server.wait()
        except KeyboardInterrupt:
            # Ctrl+C reaches the server too, which shuts itself down. Wait for it to finish.
            continue


if __name__ == "__main__":
    sys.exit(main())
