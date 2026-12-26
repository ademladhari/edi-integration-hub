"""The Grafana dashboards: explained, and built on metrics that exist."""

import json
import re
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).parents[3]
FILES = sorted((ROOT / "ops" / "grafana" / "dashboards").glob("*.json"))
DEFINED = re.compile(r'"(hub_\w+)"')
USED = re.compile(r"\bhub_\w+")


def load(path: Path) -> dict[str, Any]:
    found: dict[str, Any] = json.loads(path.read_text("utf-8"))
    return found


def metrics_in_the_code() -> set[str]:
    names: set[str] = set()
    for folder in ("libs", "services"):
        for file in (ROOT / folder).rglob("*.py"):
            names |= set(DEFINED.findall(file.read_text("utf-8")))
    return names


def test_the_three_dashboards_have_names_of_their_own() -> None:
    assert [path.stem for path in FILES] == ["overview", "partners", "queues"]
    assert len({load(path)["uid"] for path in FILES}) == 3


@pytest.mark.parametrize("path", FILES, ids=lambda path: path.stem)
def test_every_panel_says_in_one_line_what_it_shows(path: Path) -> None:
    for panel in load(path)["panels"]:
        assert 20 < len(panel["description"]) < 160, panel["title"]
        assert "\n" not in panel["description"]


@pytest.mark.parametrize("path", FILES, ids=lambda path: path.stem)
def test_every_metric_of_ours_exists(path: Path) -> None:
    known = metrics_in_the_code()
    for panel in load(path)["panels"]:
        for target in panel["targets"]:
            for name in USED.findall(target["expr"]):
                assert name in known or name.removesuffix("_bucket") in known, name
