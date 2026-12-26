"""All the way to the ERP, also when the ERP is unreliable."""

from collections.abc import AsyncIterator

import httpx
import pytest

from tests.e2e.conftest import Partner, Stack, eventually
from tests.e2e.test_intake import orders

ORDERS = 200


@pytest.fixture
async def erp(stack: Stack) -> AsyncIterator[httpx.AsyncClient]:
    """The pretend ERP. Its switches are off again after each test."""
    async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{stack.env['ERP_PORT']}") as client:
        yield client
        off = {"failure_rate": 0, "latency_ms": 0, "outage": False, "refuse_numbers": []}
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
