"""Every manual-stage hook must run in both of the verify workflow's test jobs.

Git never runs the manual-stage hooks, and the workflow names them one by one. A hook that is added
to the config but not to the workflow would never run, and nothing else would fail.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
TEST_JOBS = ("linux", "windows")
# The whole command, so nothing after it, such as `|| true`, can hide a failure.
MANUAL_RUN = re.compile(
    r"pre-commit run (\S+) --all-files --hook-stage manual --show-diff-on-failure"
)
# PyYAML reads the key `on` as True.
WORKFLOW_KEYS = {"name", True, "permissions", "concurrency", "jobs"}
VERIFY_STEP = {
    "name": "Check that both jobs passed",
    "env": {"LINUX": "${{ needs.linux.result }}", "WINDOWS": "${{ needs.windows.result }}"},
    "run": 'echo "linux: ${LINUX}, windows: ${WINDOWS}"\n'
    'test "${LINUX}" = success && test "${WINDOWS}" = success\n',
}


def problems(config: dict[str, Any], workflow: dict[str, Any]) -> list[str]:
    """Return what could let the workflow pass without every manual-stage hook passing.

    It reads the workflow's own keys, both test jobs and `verify`, not what a hook runs.
    """
    found: list[str] = []
    if not set(workflow) <= WORKFLOW_KEYS:
        # A workflow-level `env` can set SKIP, and `defaults` can change the shell.
        found.append("the workflow has a setting that could change how every job runs")
    manual = {
        hook.get("alias", hook["id"])
        for repo in config["repos"]
        for hook in repo["hooks"]
        if "manual" in hook.get("stages", [])
    }
    if not manual:
        found.append("no hook is at the manual stage")
    jobs = workflow["jobs"]
    for name in TEST_JOBS:
        named = set()
        for step in jobs[name]["steps"]:
            match = MANUAL_RUN.fullmatch(str(step.get("run", "")))
            # Any other key, such as `if` or `continue-on-error`, can skip the step or its failure.
            if match and set(step) == {"name", "run"}:
                named.add(match.group(1))
        if not set(jobs[name]) <= {"runs-on", "timeout-minutes", "steps"}:
            found.append(f"{name} has a setting that could skip it or change how its steps run")
        if named != manual:
            found.append(f"{name} runs {sorted(named)}, the manual stage has {sorted(manual)}")
    verify = jobs["verify"]
    if set(verify["needs"]) != set(jobs) - {"verify"}:
        found.append("verify does not wait for every other job")
    if verify.get("if") != "always()":
        found.append("verify can be skipped, and GitHub counts a skipped check as passed")
    if not set(verify) <= {"needs", "if", "runs-on", "timeout-minutes", "steps"}:
        found.append("verify has a setting that could hide its result")
    if verify["steps"] != [VERIFY_STEP]:
        found.append("verify does not run exactly the step that checks both jobs")
    return found


def load() -> tuple[dict[str, Any], dict[str, Any]]:
    """Read the repo's own hook config and verify workflow."""
    config = yaml.safe_load((REPO / ".pre-commit-config.yaml").read_text(encoding="utf-8"))
    workflow = yaml.safe_load((REPO / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
    return config, workflow


def test_both_jobs_run_every_manual_hook() -> None:
    assert problems(*load()) == []


def test_a_hook_missing_from_the_workflow_is_reported() -> None:
    config, workflow = load()
    config["repos"].append({"hooks": [{"id": "new-tests", "stages": ["manual"]}]})
    found = problems(config, workflow)
    assert len(found) == 2
    assert all("new-tests" in line for line in found)


def test_a_hook_missing_from_one_job_is_reported() -> None:
    config, workflow = load()
    workflow["jobs"]["windows"]["steps"].pop()
    assert [line.split()[0] for line in problems(config, workflow)] == ["windows"]


@pytest.mark.parametrize(
    "change",
    [
        {"run": "pre-commit run pytest --all-files --hook-stage manual || true"},
        {
            "run": "pre-commit run pytest --all-files --hook-stage manual --show-diff-on-failure"
            " || true"
        },
        {"continue-on-error": True},
        {"if": "false"},
        {"shell": "bash {0} || true"},
    ],
)
def test_a_step_that_can_hide_a_failure_does_not_count(change: dict[str, Any]) -> None:
    config, workflow = load()
    steps = workflow["jobs"]["linux"]["steps"]
    next(step for step in steps if "run pytest " in step.get("run", "")).update(change)
    assert [line.split()[0] for line in problems(config, workflow)] == ["linux"]


@pytest.mark.parametrize("key", ["if", "continue-on-error", "defaults", "env"])
def test_a_job_setting_that_can_hide_a_failure_is_reported(key: str) -> None:
    config, workflow = load()
    workflow["jobs"]["windows"][key] = "anything"
    assert problems(config, workflow) == [
        "windows has a setting that could skip it or change how its steps run"
    ]


def test_an_empty_manual_stage_is_reported() -> None:
    config, workflow = load()
    for repo in config["repos"]:
        repo["hooks"] = [h for h in repo["hooks"] if "manual" not in h.get("stages", [])]
    assert "no hook is at the manual stage" in problems(config, workflow)


def test_a_job_verify_does_not_wait_for_is_reported() -> None:
    config, workflow = load()
    workflow["jobs"]["verify"]["needs"] = ["linux"]
    assert problems(config, workflow) == ["verify does not wait for every other job"]


def test_a_verify_job_that_can_be_skipped_is_reported() -> None:
    config, workflow = load()
    del workflow["jobs"]["verify"]["if"]
    assert len(problems(config, workflow)) == 1


@pytest.mark.parametrize("key", ["env", "defaults"])
def test_a_workflow_setting_that_can_hide_a_failure_is_reported(key: str) -> None:
    config, workflow = load()
    workflow[key] = "anything"
    assert problems(config, workflow) == [
        "the workflow has a setting that could change how every job runs"
    ]


@pytest.mark.parametrize(
    "change", [{"run": "true"}, {"continue-on-error": True}, {"env": {"LINUX": "success"}}]
)
def test_a_verify_step_that_cannot_fail_is_reported(change: dict[str, Any]) -> None:
    config, workflow = load()
    workflow["jobs"]["verify"]["steps"][0].update(change)
    assert problems(config, workflow) == [
        "verify does not run exactly the step that checks both jobs"
    ]


def test_a_verify_job_setting_that_can_hide_a_failure_is_reported() -> None:
    config, workflow = load()
    workflow["jobs"]["verify"]["continue-on-error"] = True
    assert problems(config, workflow) == ["verify has a setting that could hide its result"]
