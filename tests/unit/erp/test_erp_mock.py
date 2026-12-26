"""The pretend ERP must behave like a careful real one, or the delivery tests prove nothing."""

import random
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from hub_erp_mock.app import create_app
from hub_erp_mock.store import Store

type Post = Callable[..., Awaitable[httpx.Response]]

ORDER = {"document_type": "order", "number": "PO-1", "lines": [{"sku": "MILK-1L"}]}


def http(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://erp")


@pytest.fixture
def client(tmp_path: Path) -> httpx.AsyncClient:
    return http(create_app(Store(tmp_path / "erp.sqlite"), random.Random(1)))


@pytest.fixture
def post(client: httpx.AsyncClient) -> Post:
    async def call(key: str = "k1", document: dict[str, Any] = ORDER) -> httpx.Response:
        return await client.post("/documents", json=document, headers={"Idempotency-Key": key})

    return call


async def switch(client: httpx.AsyncClient, **changes: Any) -> None:
    (await client.patch("/admin/switches", json=changes)).raise_for_status()


async def test_a_document_is_stored_once_per_key(client: httpx.AsyncClient, post: Post) -> None:
    assert [(await post()).status_code, (await post()).status_code] == [201, 200]
    assert (await post()).json() == {"id": 1, "new": False}
    assert (await post("k2")).json() == {"id": 2, "new": True}
    assert (await client.get("/documents/count")).json() == {"documents": 2}
    (first,) = [d for d in (await client.get("/documents?number=PO-1")).json() if d["key"] == "k1"]
    assert first["document"] == ORDER


async def test_a_key_cannot_be_used_for_another_document(post: Post) -> None:
    await post()
    assert (await post("k1", ORDER | {"number": "PO-2"})).status_code == 422


async def test_a_document_needs_a_key(client: httpx.AsyncClient) -> None:
    assert (await client.post("/documents", json=ORDER)).status_code == 422


async def test_it_remembers_after_a_restart(tmp_path: Path) -> None:
    for expected in (201, 200):
        client = http(create_app(Store(tmp_path / "erp.sqlite")))
        answer = await client.post("/documents", json=ORDER, headers={"Idempotency-Key": "k"})
        assert answer.status_code == expected


async def test_outage_and_refusal(client: httpx.AsyncClient, post: Post) -> None:
    await switch(client, outage=True)
    assert (await post()).status_code == 503
    await switch(client, outage=False, refuse_numbers=["PO-1"])
    assert (await post()).status_code == 422
    assert (await post("k2", ORDER | {"number": "PO-2"})).status_code == 201
    assert (await client.get("/documents/count")).json() == {"documents": 1}


async def test_half_of_the_random_failures_come_after_storing(
    client: httpx.AsyncClient, post: Post
) -> None:
    await switch(client, failure_rate=0.4)
    codes = [(await post(f"k{n}")).status_code for n in range(500)]
    assert 60 < codes.count(503) < 140
    assert 60 < codes.count(500) < 140
    stored = (await client.get("/documents/count")).json()["documents"]
    assert stored == codes.count(201) + codes.count(500)


@pytest.mark.parametrize("wrong", [{"failure_rate": 2}, {"outage": "yes"}, {"fail": True}])
async def test_wrong_switches_are_refused(client: httpx.AsyncClient, wrong: dict[str, Any]) -> None:
    assert (await client.patch("/admin/switches", json=wrong)).status_code == 422
    assert (await client.get("/admin/switches")).json()["outage"] is False
