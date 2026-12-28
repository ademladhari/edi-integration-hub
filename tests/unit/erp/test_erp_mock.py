"""The pretend ERP must behave like a careful real one, or the delivery tests prove nothing."""

import random
from collections import Counter
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from edi_mapping import OrderResponse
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


# --- Answers to orders ----------------------------------------------------------------------

FULL_ORDER = {
    "document_type": "order",
    "number": "PO-7",
    "requested_delivery": "2027-01-15",
    "currency": "EUR",
    "buyer": {"gln": "9521000000018"},
    "supplier": {"gln": "9522000000022"},
    "lines": [
        {"number": "1", "sku": "MILK-1L", "quantity": "1", "unit": "piece", "unit_price": "0.89"},
        {"number": "2", "sku": "BUTTER-250G", "quantity": "7.5", "unit": "piece"},
    ],
}


async def waiting(client: httpx.AsyncClient) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = (await client.get("/order-responses")).json()
    return found


async def test_every_order_is_answered_until_somebody_has_the_answer(
    client: httpx.AsyncClient, post: Post
) -> None:
    await post("k1", FULL_ORDER)
    await post("k1", FULL_ORDER)  # a repeated delivery isn't a second order
    await post("k2", {"document_type": "invoice", "number": "RE-1"})
    (answer,) = await waiting(client)
    assert (answer["order_key"], answer["document"]["decision"]) == ("k1", "accepted")
    assert OrderResponse.model_validate(answer["document"])
    assert await waiting(client) == [answer]
    for _ in range(2):  # saying it twice does no harm
        (
            await client.post("/order-responses/taken", json={"ids": [answer["id"]]})
        ).raise_for_status()
    assert await waiting(client) == []


@pytest.mark.parametrize(
    ("decision", "confirmed", "lines"),
    [
        ("accepted", ["1", "7.5"], ["accepted", "accepted"]),
        ("changed", ["1", "7.5"], ["changed", "accepted"]),  # 80% of 1, rounded up
        ("rejected", ["0", "0"], ["rejected", "rejected"]),
    ],
)
async def test_the_answer_to_one_order_can_be_chosen(
    client: httpx.AsyncClient, post: Post, decision: str, confirmed: list[str], lines: list[str]
) -> None:
    await switch(client, decisions={"PO-7": decision}, share_rejected=1)
    await post("k1", FULL_ORDER)
    await post("k2", FULL_ORDER | {"number": "PO-8"})
    chosen, other = (answer["document"] for answer in await waiting(client))
    assert chosen["decision"] == decision
    assert [line["confirmed"] for line in chosen["lines"]] == confirmed
    assert [line["decision"] for line in chosen["lines"]] == lines
    assert ("reason" in chosen) == (decision != "accepted")
    assert ("delivery" in chosen) == (decision != "rejected")
    assert OrderResponse.model_validate(chosen)
    assert other["decision"] == "rejected"  # from the general share


async def test_a_random_mix_of_answers(client: httpx.AsyncClient, post: Post) -> None:
    await switch(client, share_changed=0.3, share_rejected=0.2)
    for number in range(300):
        await post(f"k{number}", FULL_ORDER | {"number": f"PO-{number}"})
    answers = (await client.get("/order-responses", params={"limit": 1000})).json()
    found = Counter(answer["document"]["decision"] for answer in answers)
    assert 65 < found["changed"] < 115
    assert 40 < found["rejected"] < 80
    assert found.total() == 300


async def test_no_answers_while_the_erp_is_down(client: httpx.AsyncClient) -> None:
    await switch(client, outage=True)
    assert (await client.get("/order-responses")).status_code == 503


async def test_the_numbers_show_what_came_twice(client: httpx.AsyncClient, post: Post) -> None:
    for key, number in (("k1", "PO-r1-1"), ("k2", "PO-r1-1"), ("k3", "PO-r1-2"), ("k4", "PO-r2-1")):
        await post(key, ORDER | {"number": number})
    assert (await client.get("/documents/numbers?part=-r1-")).json() == [
        {"type": "order", "number": "PO-r1-1", "copies": 2},
        {"type": "order", "number": "PO-r1-2", "copies": 1},
    ]
