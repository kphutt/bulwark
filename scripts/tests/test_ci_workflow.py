"""Every manual-stage hook must run in both of the verify workflow's test jobs.

Git never runs the manual-stage hooks, and the workflow names them one by one. A hook that is added
to the config but not to the workflow would never run, and nothing else would fail.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

REPO = Path(__file__).resolve().parents[2]
TEST_JOBS = ("linux", "windows")
MANUAL_RUN = re.compile(r"pre-commit run (\S+) --all-files --hook-stage manual\b.*")


def problems(config: dict[str, Any], workflow: dict[str, Any]) -> list[str]:
    """Return every way the workflow could pass without running a manual-stage hook."""
    found: list[str] = []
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
        runs = [MANUAL_RUN.fullmatch(str(step.get("run", ""))) for step in jobs[name]["steps"]]
        named = {match.group(1) for match in runs if match}
        if named != manual:
            found.append(f"{name} runs {sorted(named)}, the manual stage has {sorted(manual)}")
    verify = jobs["verify"]
    if set(verify["needs"]) != set(jobs) - {"verify"}:
        found.append("verify does not wait for every other job")
    if verify.get("if") != "always()":
        found.append("verify can be skipped, and GitHub counts a skipped check as passed")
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
