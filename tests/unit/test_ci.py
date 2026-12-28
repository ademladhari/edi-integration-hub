"""Checks on the CI itself. A mistake there shows nowhere else: everything simply stays green."""

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).parents[2]
WORKFLOWS = sorted((ROOT / ".github" / "workflows").glob("*.yml"))
CI = (ROOT / ".github" / "workflows" / "ci.yml").read_text("utf-8")


def test_the_last_job_waits_for_every_other_job() -> None:
    """Branch protection only asks for that job, so a job missing here could fail unnoticed."""
    jobs: dict[str, Any] = yaml.safe_load(CI)["jobs"]
    gate = jobs.pop("passed")
    assert sorted(gate["needs"]) == sorted(jobs)
    assert gate["if"] == "always()"


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda path: path.name)
def test_actions_are_pinned_to_a_commit(path: Path) -> None:
    """A version like v7 can be moved to other code by whoever takes over the action."""
    used = re.findall(r"uses: (\S+)", path.read_text("utf-8"))
    assert used
    assert [name for name in used if not re.search(r"@[0-9a-f]{40}$", name)] == []


def test_ci_and_the_images_use_the_same_tools() -> None:
    dockerfile = (ROOT / "ops" / "services" / "Dockerfile").read_text("utf-8")
    uv = re.search(r"uv==([\d.]+)", dockerfile)
    node = re.search(r"FROM node:(\d+)", dockerfile)
    assert uv
    assert node
    assert f'UV_VERSION: "{uv[1]}"' in CI
    assert f'node-version: "{node[1]}"' in CI
