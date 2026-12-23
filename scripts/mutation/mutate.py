"""Mutation-test the lines a branch changed in one Python file, with poodle.

Run from anywhere inside the repo, after committing:

    python scripts/mutation/mutate.py skills/backlogs/scripts/check_backlog.py

It mutates the file as committed at HEAD, only on the lines HEAD changed since it forked
from the base (origin/main unless --base says otherwise), and runs the tests on each mutant.
The tests are `pytest -x -q <folder>`, where the folder is the file's own unless --tests
names another. A mutant counts as killed only when a test fails or collection stops.

It exits 0 only when every mutant on the changed lines was killed. It exits 1 when one
survived, timed out or broke the run, when the tests fail with no mutant, when no mutant
lands on a changed line, when the file or its tests have uncommitted changes, or when a
path holds anything but letters, digits, `_`, `.`, `/` and `-`.

The whole poodle run stops after --timeout seconds, 3600 unless given. A run that stops
there exits 1 and prints poodle's counts so far: the mutants it tested out of its total,
how many a test killed or that broke the test run, how many survived, timed out or failed
to run. It stops poodle's whole process tree, its worker processes too, so nothing keeps
running or holds the temporary checkout open.

It needs uv. The first run builds a virtualenv in .mutation/ from requirements.txt, every
package pinned by hash and installed from wheels only. poodle runs each mutant in its own
copy of a temporary checkout, so the working tree is never mutated. The copy holds every
committed file, names that start with a dot included, but not `.git`. poodle's docs:
https://poodle.readthedocs.io/en/main/

By default the tests run in that virtualenv too, so they can import only the standard
library, pytest and the repo's own files. A repo whose tests need their own packages names
its own interpreter with --python, which must be able to import pytest. In a uv workspace:

    uv sync --all-packages
    python scripts/mutation/mutate.py app/src/pkg/m.py --tests app/tests --python .venv/bin/python

The tests then run with that interpreter. Its environment may hold the repo's own packages
installed in editable mode, which point at the working tree, not at poodle's copy. So each
test run puts the folder the mutated file imports from first on the import path, and fails
as not caught when the tests loaded the file from anywhere outside poodle's copy.
"""

from __future__ import annotations

import argparse
import contextlib
import functools
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
from copy import deepcopy
from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath

HERE = Path(__file__).resolve().parent
LOCK = HERE / "requirements.txt"
VERDICT = HERE / "pytest_verdict.py"
PYTHON = "3.13"
PYTEST_ARGS = ["-x", "-q", "-p", "no:cacheprovider"]
# poodle formats the test command with str.format, then splits it with shlex, so a path
# with a space, quote, backslash or brace would break it. A leading "-" would make the
# tests path a pytest option. Such paths are refused.
PLAIN_PATH = re.compile(r"[\w.][\w./-]*")
UNSAFE_IN_COMMAND = re.compile(r"[\s\"'{}]")
# A git pathspec that leaves out the bytecode caches Python writes on import.
NOT_CACHE = ":(exclude,glob)**/__pycache__/**"
# poodle drops mutants on lines with these comments after mutate.py picks them, which
# would leave a changed line untested and still pass. A file with one is refused.
NO_MUTATE = re.compile(r"#\s*(nomut|pragma:\s*no mutate)", re.I)
# Few workers: on Windows, 16 workers timed out most mutants in a sibling repo's trial,
# and 4 timed out none.
WORKERS = 4
TIMEOUT_SECONDS = 3600  # the whole poodle run, clean run included, unless --timeout says
HUNK = re.compile(r"^@@ -\S+ \+(\d+)(?:,(\d+))? @@", re.M)
FOUND = "Mutant Found"  # poodle's MutantTrialResult.RC_FOUND
# The lines poodle 1.4.0 prints as it goes (core.py and run.py). It writes its report only
# when every mutant is done, so these lines are the only counts a stopped run leaves.
IDENTIFIED = re.compile(r"Identified (\d+) mutants")
COMPLETED = re.compile(
    r"COMPLETED\s+(\d+)/(\d+)\s+FOUND\s+(\d+)\s+NOT FOUND\s+(\d+)"
    r"\s+TIMEOUT\s+(\d+)\s+ERRORS\s+(\d+)"
)


def git(*args: str, cwd: Path) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout.strip()


def venv_bin(venv: Path, name: str) -> Path:
    folder = venv / ("Scripts" if os.name == "nt" else "bin")
    return folder / (name + (".exe" if os.name == "nt" else ""))


def ensure_venv(root: Path) -> Path:
    """Build the pinned virtualenv, or reuse it while the lock file is unchanged."""
    venv = root / ".mutation" / "venv"
    stamp = venv / "lock.sha256"
    digest = hashlib.sha256(LOCK.read_bytes()).hexdigest()
    if stamp.is_file() and stamp.read_text(encoding="utf-8") == digest:
        return venv
    subprocess.run(["uv", "venv", "--quiet", "--clear", "--python", PYTHON, str(venv)], check=True)
    python = venv_bin(venv, "python")
    install = ["uv", "pip", "install", "--quiet", "--python", str(python)]
    install += ["--require-hashes", "--only-binary", ":all:", "--no-deps", "-r", str(LOCK)]
    subprocess.run(install, check=True)
    stamp.write_text(digest, encoding="utf-8")
    return venv


def changed_lines(diff: str) -> set[int]:
    """The new-side line numbers of a `git diff -U0` for one file."""
    lines: set[int] = set()
    for start, count in HUNK.findall(diff):
        first = int(start)
        lines.update(range(first, first + (1 if count == "" else int(count))))
    return lines


def keep_changed(lines, config, parsed_ast, file_lines, *_, **__):
    """Every built-in poodle mutator's mutants that touch one of `lines`."""
    from poodle.mutate import builtin_mutators

    kept = []
    for cls in builtin_mutators.values():
        mutator = cls(config=config, echo=print)
        made = mutator.create_mutations(parsed_ast=deepcopy(parsed_ast), file_lines=file_lines)
        kept += [m for m in made or [] if set(lines) & set(range(m.lineno, m.end_lineno + 1))]
    return kept


def only_lines(lines: list[int]):
    """A poodle mutator for `lines`. poodle pickles it into each worker, so no closure."""
    return functools.partial(keep_changed, tuple(sorted(lines)))


def import_root(module: str, tree: Path) -> str:
    """The folder Python imports `module` from: the first folder up with no __init__.py."""
    folder = PurePosixPath(module).parent
    while folder.name and (tree / folder / "__init__.py").is_file():
        folder = folder.parent
    return folder.as_posix()


def config_text(
    module: str,
    tests: str,
    python: PurePath,
    lines: set[int],
    out: PurePath,
    own: PurePath,
    root: str,
) -> str:
    """poodle's config, a Python file it imports from the folder it runs in.

    poodle splits the test command with shlex, which drops backslashes, so the interpreter
    and script paths are written with forward slashes, which Windows also accepts. Every
    setting poodle would otherwise read from the checkout's poodle.toml or pyproject.toml
    comes from `own`, a folder only this command writes: an empty config file there, and
    the folder poodle deletes and refills with its copies. `root` is the folder, inside
    poodle's copy, that pytest_verdict.py puts first on the import path.

    By default poodle leaves dotfiles out of its copies, so a test that reads one fails with
    no mutant; DOTGLOB adds them. `.git` stays out: in the checkout it is a file that names
    the real repo, so a test that runs git in a copy would act on that repo.
    """
    paths = [f'"{python.as_posix()}"', "-I", f'"{VERDICT.as_posix()}"']
    command = " ".join([*paths, *PYTEST_ARGS, tests])
    env = {"MUTATE_MODULE": module, "MUTATE_IMPORT_ROOT": root}
    return (
        "import sys\n"
        f"sys.path.insert(0, {json.dumps(HERE.as_posix())})\n"
        "from mutate import only_lines\n"
        "from wcmatch import glob\n"
        f"config_file = {json.dumps((own / 'empty.toml').as_posix())}\n"
        f"work_folder = {json.dumps((own / 'work').as_posix())}\n"
        'runner = "command_line"\n'
        f"max_workers = {WORKERS}\n"
        # "." and not the file's folder: poodle runs the tests in its copy only when the
        # source folder is the folder it runs in.
        'source_folders = ["."]\n'
        "file_copy_flags = glob.GLOBSTAR | glob.NODIR | glob.DOTGLOB\n"
        'file_copy_filters = [".git", "__pycache__/**"]\n'
        f"only_files = [{json.dumps(module)}]\n"
        'skip_mutators = ["all"]\n'
        f"add_mutators = [only_lines({sorted(lines)!r})]\n"
        f'runner_opts = {{"command_line": {json.dumps(command)}, '
        f'"command_line_env": {json.dumps(env)}}}\n'
        'reporters = ["json"]\n'
        f'reporter_opts = {{"json_report_file": {json.dumps(out.as_posix())}, '
        '"json_report_found": True, "json_report_not_found": True}\n'
    )


def report(results: dict, module: str, lines: set[int]) -> int:
    """Print poodle's JSON results; 0 only when a test killed every mutant.

    A mutant of another file, or on no changed line, is a problem: poodle matches
    `only_files` as a pattern, so a file elsewhere with the same path ending could match.
    """
    trials = results.get("mutant_trials") or []
    expected = (results.get("summary") or {}).get("trials")
    problems = []
    for trial in trials:
        mutant, result = trial["mutant"], trial["result"]
        # poodle writes the path with the platform's separator; PureWindowsPath reads both.
        path = PureWindowsPath(mutant["source_file"]).as_posix()
        span = set(range(mutant["lineno"], mutant["end_lineno"] + 1))
        killed = result.get("found") and result.get("reason_code") == FOUND
        if killed and path == module and lines & span:
            continue
        where = f"{path}:{mutant['lineno']}"
        diff = mutant.get("unified_diff") or ""
        problems.append(f"{where} {mutant['mutator_name']} {result.get('reason_code')}\n{diff}")
    for problem in problems:
        print(problem)
    print(f"{len(trials) - len(problems)} killed, {len(problems)} not killed")
    if not trials or expected != len(trials):
        print(f"poodle counted {expected} mutants but reported {len(trials)}")
        return 1
    return 1 if problems else 0


def stopped(seconds: int, output: list[str]) -> str:
    """What a run stopped after `seconds` had done, from the lines poodle printed."""
    head = f"poodle ran past {seconds} seconds"
    for line in reversed(output):
        if done := COMPLETED.search(line):
            tested, total, found, survived, timeout, errors = done.groups()
            return (
                f"{head}, after {tested} of {total} mutants: {found} killed or broke the run, "
                f"{survived} survived, {timeout} timed out, {errors} failed to run"
            )
    for line in output:
        if found := IDENTIFIED.search(line):
            return f"{head}, before it finished any of its {found.group(1)} mutants"
    return f"{head}, before it counted the mutants"


def kill_tree(process: subprocess.Popen) -> None:
    """Stop `process` and every process it started, so none outlives the run.

    Killing poodle alone leaves its worker processes running: on Windows they keep the
    temporary checkout open, so it cannot be removed.
    """
    if os.name == "nt":
        kill = ["taskkill", "/F", "/T", "/PID", str(process.pid)]
        subprocess.run(kill, capture_output=True)
    else:
        # start_new_session made poodle's process id its group's id. The group may have
        # exited already.
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)


def run_poodle(command: list[str], tree: Path, env: dict[str, str], seconds: int):
    """Run poodle in `tree`, passing its output through; its exit code, or None past `seconds`.

    The second value is every line poodle printed. Its bytes go out as they came, so no
    character can fail to encode on the way.
    """
    process = subprocess.Popen(
        command,
        cwd=tree,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        start_new_session=os.name != "nt",
    )
    late = threading.Event()

    def stop():
        late.set()
        kill_tree(process)

    timer = threading.Timer(seconds, stop)
    timer.start()
    output = []
    sys.stdout.flush()  # what this command printed first goes out first
    try:
        # The pipe closes only when poodle and every process holding it have exited, so
        # reading it to the end waits until none of them still holds the checkout.
        for line in process.stdout:
            # Once the kill starts, a test run it cuts short ends as if a test failed, and
            # poodle could count its mutant as killed: those lines are dropped.
            if late.is_set():
                continue
            sys.stdout.buffer.write(line)
            sys.stdout.buffer.flush()
            output.append(line.decode("utf-8", errors="replace"))
    except BaseException:  # Ctrl-C too: in its own session, poodle would not get it
        kill_tree(process)
        raise
    finally:
        timer.cancel()
        process.stdout.close()
        code = process.wait()
    return (None if late.is_set() else code), output


def remove_tree(root: Path, tree: Path, admin: str | None) -> None:
    """Remove the checkout this run added, and its registration in git, and no other.

    `git worktree remove` fails while a process holds a file in the checkout. Then this
    removes `admin`, the folder where git registered the checkout, by hand, if this run
    got as far as reading it, and the checkout goes with the temporary folder around it.
    `git worktree prune` would also drop another checkout's stale registration.
    """
    remove = ["git", "worktree", "remove", "--force", str(tree)]
    done = subprocess.run(remove, cwd=root, capture_output=True, text=True)
    if done.returncode:
        print(f"git worktree remove failed, so removing it by hand: {done.stderr.strip()}")
        if admin:
            shutil.rmtree(admin, ignore_errors=True)


def target_python(python: str, env: dict[str, str]) -> Path | None:
    """The interpreter --python names, or None after saying why it cannot run the tests."""
    path = Path(python).absolute()
    if not path.is_file():
        print(f"no such interpreter: {python}")
        return None
    check = [str(path), "-I", "-c", "import pytest"]
    if subprocess.run(check, env=env, capture_output=True).returncode:
        print(f"{python} cannot import pytest; install pytest in that environment")
        return None
    return path


def run(
    module: str,
    tests: str,
    base: str,
    python: str | None = None,
    seconds: int = TIMEOUT_SECONDS,
) -> int:
    for path in (module, tests):
        if not PLAIN_PATH.fullmatch(path):
            print(f"path has a character this command refuses: {path}")
            return 1
    root = Path(git("rev-parse", "--show-toplevel", cwd=Path.cwd()))
    for path in (module, tests):
        if not (root / path).exists():
            print(f"no such path: {path}")
            return 1
    # Importing the code writes __pycache__/ next to it; those caches are not a change.
    if git("status", "--porcelain", "--", module, tests, NOT_CACHE, cwd=root):
        print(f"{module} or {tests} has uncommitted changes; commit them first")
        return 1
    fork = git("merge-base", base, "HEAD", cwd=root)
    # interHunkContext=0 keeps git from joining hunks across unchanged lines.
    diff = ["-c", "diff.interHunkContext=0", "diff", "-U0", "--no-ext-diff", "--no-textconv"]
    lines = changed_lines(git(*diff, fork, "HEAD", "--", module, cwd=root))
    if not lines:
        print(f"{module} has no line changed since {base}")
        return 1
    if NO_MUTATE.search(git("show", f"HEAD:{module}", cwd=root)):
        print(f"{module} has a nomut or 'pragma: no mutate' comment, which would hide mutants")
        return 1
    print(f"mutating lines {sorted(lines)} of {module}")
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    tester = target_python(python, env) if python else None
    if python and not tester:
        return 1
    venv = ensure_venv(root)
    tester = tester or venv_bin(venv, "python")
    for path in (tester, VERDICT):
        if UNSAFE_IN_COMMAND.search(path.as_posix()):
            print(f"path has a character poodle's test command would misread: {path}")
            return 1
    # A folder a process still held when the run ended is left, not raised over.
    with tempfile.TemporaryDirectory(prefix="mutate-", ignore_cleanup_errors=True) as tmp:
        own = Path(tmp) / "own"
        own.mkdir()
        (own / "empty.toml").write_text("", encoding="utf-8")
        tree, out = Path(tmp) / "tree", own / "poodle.json"
        git("worktree", "add", "--quiet", "--detach", str(tree), "HEAD", cwd=root)
        admin = None
        try:
            admin = git("rev-parse", "--absolute-git-dir", cwd=tree)
            if any((tree / name).exists() for name in ("poodle_config.py", "poodle_config")):
                print("the checkout has its own poodle_config, which poodle would import")
                return 1
            imports = import_root(module, tree)
            config = config_text(module, tests, tester, lines, out, own, imports)
            with open(tree / "poodle_config.py", "x", encoding="utf-8") as file:
                file.write(config)
            poodle = [str(venv_bin(venv, "poodle"))]
            code, output = run_poodle(poodle, tree, env, seconds)
            if code is None:
                print(stopped(seconds, output))
                return 1
            if code == 5:  # poodle's "no mutants found"
                print(f"no mutant on the lines {module} changed since {base}")
                return 1
            if code:
                print(f"poodle exited {code}: the tests failed with no mutant, or it broke")
                return 1
            results = json.loads(out.read_text(encoding="utf-8"))
        finally:
            remove_tree(root, tree, admin)
    return report(results, module, lines)


def timeout_seconds(text: str) -> int:
    """A --timeout value: a whole number of seconds, 1 or more."""
    value = int(text)  # argparse reports a ValueError as an invalid value
    if value < 1:
        raise argparse.ArgumentTypeError(f"not a whole number of seconds above 0: {text}")
    return value


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("module", help="the Python file to mutate, relative to the repo root")
    parser.add_argument("--tests", help="the test folder or file (default: the file's folder)")
    parser.add_argument("--base", default="origin/main", help="the ref to diff against")
    parser.add_argument(
        "--python", help="the interpreter to run the tests with (default: the command's own)"
    )
    parser.add_argument(
        "--timeout",
        type=timeout_seconds,
        default=TIMEOUT_SECONDS,
        help=f"stop poodle after this many seconds (default: {TIMEOUT_SECONDS})",
    )
    args = parser.parse_args(argv)
    tests = Path(args.tests).as_posix() if args.tests else Path(args.module).parent.as_posix()
    return run(Path(args.module).as_posix(), tests, args.base, args.python, args.timeout)


if __name__ == "__main__":
    sys.exit(main())
