"""Grafana on the running stack: the dashboards of the repo, and data in every panel."""

import asyncio
import json
import subprocess
import sys
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest

from tests.e2e.conftest import ROOT, Stack, eventually

DASHBOARDS = sorted((ROOT / "ops" / "grafana" / "dashboards").glob("*.json"))


@pytest.fixture
async def grafana(stack: Stack) -> AsyncIterator[httpx.AsyncClient]:
    login = (stack.env["GRAFANA_USER"], stack.env["GRAFANA_PASSWORD"])
    base = f"http://127.0.0.1:{stack.env['GRAFANA_PORT']}"
    async with httpx.AsyncClient(base_url=base, auth=login) as client:
        yield client


async def test_grafana_shows_what_is_in_the_repo_and_lets_no_one_change_it(
    grafana: httpx.AsyncClient,
) -> None:
    files = {content["uid"]: content for content in map(_load, DASHBOARDS)}

    async def shown(uid: str) -> dict[str, Any]:
        found: dict[str, Any] = (await grafana.get(f"/api/dashboards/uid/{uid}")).json()
        return found

    async def same_as_the_files() -> None:
        listed = (await grafana.get("/api/search", params={"type": "dash-db"})).json()
        assert {entry["uid"] for entry in listed} == set(files)
        for uid, expected in files.items():
            for part in ("title", "description", "panels", "templating"):
                assert (await shown(uid))["dashboard"][part] == expected[part], f"{uid}: {part}"

    await eventually(same_as_the_files, 40)  # Grafana looks at the files every 15 seconds
    for uid in files:
        found = await shown(uid)
        assert found["meta"]["provisioned"] is True
        change = {"dashboard": found["dashboard"] | {"title": "changed"}, "overwrite": True}
        assert (await grafana.post("/api/dashboards/db", json=change)).status_code == 400


async def test_after_some_traffic_every_panel_has_data(grafana: httpx.AsyncClient) -> None:
    command = [sys.executable, str(ROOT / "tools/stack/traffic.py"), "--minutes", "0.6"]
    await asyncio.to_thread(subprocess.run, command, check=True)

    async def all_filled() -> None:
        empty = []
        for path in DASHBOARDS:
            for panel in _load(path)["panels"]:
                for target in panel["targets"]:
                    if not await _has_data(grafana, target["expr"]):
                        empty.append(f"{path.stem}: {panel['title']} ({target['refId']})")
        assert empty == []

    await eventually(all_filled)


def _load(path: Any) -> dict[str, Any]:
    found: dict[str, Any] = json.loads(path.read_text("utf-8"))
    return found


async def _has_data(grafana: httpx.AsyncClient, query: str) -> bool:
    """Ask the way a panel does: through Grafana, with its variables filled in."""
    query = query.replace("$__rate_interval", "1m").replace("$partner", ".*")
    path = "/api/datasources/proxy/uid/prometheus/api/v1/query"
    answer = (await grafana.get(path, params={"query": query})).raise_for_status().json()
    return any(row["value"][1] != "NaN" for row in answer["data"]["result"])
