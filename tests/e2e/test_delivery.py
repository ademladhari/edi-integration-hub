"""All the way to the ERP, also when the ERP is unreliable."""

import asyncio
from collections.abc import AsyncIterator

import httpx
import pytest

from tests.e2e.conftest import ROOT, Partner, Stack, eventually
from tests.e2e.test_intake import orders

ORDERS = 200


@pytest.fixture
async def erp(stack: Stack) -> AsyncIterator[httpx.AsyncClient]:
    """The pretend ERP. Its switches are off again after each test."""
    async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{stack.env['ERP_PORT']}") as client:
        yield client
        off = {"failure_rate": 0, "latency_ms": 0, "outage": False, "refuse_numbers": []}
        off |= {"decisions": {}}
        (await client.patch("/admin/switches", json=off)).raise_for_status()


def ids_of(stack: Stack, run: str) -> set[str]:
    rows = stack.rows(
        "SELECT m.id FROM messages m JOIN interchanges i ON i.id = m.interchange_id"
        " WHERE i.source_name LIKE %s",
        f"{run}%",
    )
    return {str(row["id"]) for row in rows}


async def test_with_a_failure_rate_of_30_percent_every_order_arrives_once(
    stack: Stack, partner_a: Partner, erp: httpx.AsyncClient, run: str
) -> None:
    (await erp.patch("/admin/switches", json={"failure_rate": 0.3})).raise_for_status()
    await partner_a.upload_all(orders(run, ORDERS))

    async def all_delivered() -> None:
        assert stack.statuses(run) == {"DELIVERED": ORDERS}

    await eventually(all_delivered, 100)
    stored = set()
    for number in range(ORDERS):
        found = (await erp.get("/documents", params={"number": f"{run}-{number}"})).json()
        assert len(found) == 1, f"{run}-{number} is there {len(found)} times"
        stored.add(found[0]["key"])
    assert stored == ids_of(stack, run)
    tries = stack.rows(
        "SELECT count(*) AS tries, count(*) FILTER (WHERE status_code = 500) AS answer_lost"
        " FROM delivery_attempts WHERE message_id::text = ANY(%s)",
        list(ids_of(stack, run)),
    )
    assert tries[0]["tries"] > ORDERS * 1.2
    assert tries[0]["answer_lost"] > 0, "no try failed after storing, the case that matters most"


@pytest.fixture
async def api(stack: Stack) -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(
        base_url=f"http://127.0.0.1:{stack.env['API_PORT']}",
        headers={"X-API-Key": stack.env["API_KEY"]},
    ) as client:
        yield client


async def test_an_outage_then_a_resend_and_a_refusal(
    stack: Stack, partner_a: Partner, erp: httpx.AsyncClient, api: httpx.AsyncClient, run: str
) -> None:
    """Takes a good minute: the delivery service first has to use up all its tries."""
    (await erp.patch("/admin/switches", json={"outage": True})).raise_for_status()
    await partner_a.upload_all(orders(run, 20))

    async def all_dead() -> None:
        assert stack.statuses(run) == {"DEAD": 20}

    await eventually(all_dead, 100)
    found = (await api.get("/api/messages", params={"status": "DEAD", "number": run})).json()
    assert found["total"] == 20

    switches = {"outage": False, "refuse_numbers": [f"{run}-7"]}
    (await erp.patch("/admin/switches", json=switches)).raise_for_status()
    ids = [item["id"] for item in found["items"]]
    result = (await api.post("/api/messages/resend", json={"ids": ids})).json()
    assert sorted(result["done"]) == sorted(ids)

    async def all_but_one_delivered() -> None:
        assert stack.statuses(run) == {"DELIVERED": 19, "DEAD": 1}

    await eventually(all_but_one_delivered)
    (refused,) = [item["id"] for item in found["items"] if item["document_number"] == f"{run}-7"]
    detail = (await api.get(f"/api/messages/{refused}")).json()
    codes = [attempt["status_code"] for attempt in detail["attempts"]]
    assert codes == [503] * 11 + [422], "11 tries in the outage, one for the refusal"


async def test_a_corrected_mapping_and_a_reprocess(
    stack: Stack, partner_a: Partner, api: httpx.AsyncClient, run: str
) -> None:
    table = ROOT / "mappings" / "partners" / "partner-a" / "products.csv"
    good = table.read_bytes()

    async def nothing_on_its_way() -> None:
        """The responses to the orders of other tests need this table as well."""
        on_the_way = ("CREATED", "RECEIVED", "VALIDATED", "MAPPED")
        query = "SELECT count(*) FROM messages WHERE status = ANY(%s)"
        assert stack.rows(query, list(on_the_way)) == [{"count": 0}]

    await asyncio.sleep(3)  # the hub asks the ERP for new answers every two seconds
    await eventually(nothing_on_its_way)
    try:
        table.write_bytes(good.replace(b"9522000010021,BUTTER-250G\n", b""))
        await partner_a.upload_all(orders(run, 1))

        async def failed() -> None:
            assert stack.statuses(run) == {"FAILED": 1}

        await eventually(failed)
    finally:
        table.write_bytes(good)
    ids = list(ids_of(stack, run))
    result = (await api.post("/api/messages/reprocess", json={"ids": ids})).json()
    assert result["done"] == ids

    async def delivered() -> None:
        assert stack.statuses(run) == {"DELIVERED": 1}

    await eventually(delivered)
