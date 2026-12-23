"""Python checks that need more than one command, run as hooks from .pre-commit-config.yaml.

    python scripts/python_checks.py core-alone   # the core's tests, with only the core installed
    python scripts/python_checks.py audit        # pip-audit over every locked dependency

core-alone turns "the core never imports a game pack" (decision 0003) into a check. It syncs a
second environment, .venv-core/, that holds bulwark-core and the dev tools but no pack, and runs
the core's tests there. A separate folder keeps the main .venv/ whole for everything else.

audit exports the exact versions and hashes in uv.lock, leaving out the workspace's own members,
and has pip-audit look each one up in the vulnerability database, without pip resolving anything.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
CORE_ENV = REPO / ".venv-core"


def uv() -> list[str]:
    """Return the command for uv: the pinned one beside this Python, else the one on PATH.

    A hook runs this script with the Python of its own environment, which holds the uv version
    pinned in .pre-commit-config.yaml.
    """
    beside = Path(sys.executable).parent / ("uv.exe" if os.name == "nt" else "uv")
    if beside.is_file():
        return [str(beside)]
    found = shutil.which("uv")
    if found is None:
        sys.exit("error: uv is not installed. See the contributor guide.")
    return [found]


def run(command: list[str], env: dict[str, str] | None = None) -> int:
    return subprocess.run(command, cwd=REPO, env=env, check=False).returncode  # noqa: S603


def core_alone() -> int:
    env = dict(os.environ, UV_PROJECT_ENVIRONMENT=str(CORE_ENV))
    env.pop("VIRTUAL_ENV", None)
    command = [
        *uv(),
        "run",
        "--frozen",
        "--package",
        "bulwark-core",
        "--exact",
        "--group",
        "dev",
        "python",
        "-I",
        "-m",
        "pytest",
        "-q",
        "core/tests",
    ]
    return run(command, env)


def audit() -> int:
    with tempfile.TemporaryDirectory() as folder:
        requirements = Path(folder) / "requirements.txt"
        export = [
            *uv(),
            "export",
            "--frozen",
            "--quiet",
            "--format",
            "requirements.txt",
            "--all-packages",
            "--all-groups",
            "--no-emit-workspace",
            "--output-file",
            str(requirements),
        ]
        if code := run(export):
            return code
        pip_audit = [
            *uv(),
            "run",
            "--frozen",
            "python",
            "-I",
            "-m",
            "pip_audit",
            "--requirement",
            str(requirements),
            "--require-hashes",
            "--disable-pip",
            "--progress-spinner",
            "off",
        ]
        return run(pip_audit)


CHECKS = {"core-alone": core_alone, "audit": audit}


def main(argv: list[str]) -> int:
    if len(argv) != 1 or argv[0] not in CHECKS:
        print(f"usage: python scripts/python_checks.py {{{','.join(CHECKS)}}}", file=sys.stderr)
        return 2
    return CHECKS[argv[0]]()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
