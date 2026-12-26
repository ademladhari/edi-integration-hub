"""Delivery on a real database and broker, to the pretend ERP."""

import asyncio
import random
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import pytest
from aio_pika.abc import AbstractChannel
from prometheus_client import REGISTRY
from sqlalchemy import func, select

from hub_common import queues
from hub_common.db import Sessions
from hub_common.lifecycle import Status, change_status, record_received
from hub_common.models import DeliveryAttempt, Interchange, Message, MessageEvent, Partner
from hub_common.settings import HubSettings
from hub_common.worker import consume
from hub_delivery.service import Delivery
from hub_erp_mock.app import create_app
from hub_erp_mock.store import Store


class Setup:
    """A partner with mapped messages, a pretend ERP, and a running delivery service."""

    def __init__(
        self, partner: str, sessions: Sessions, channel: AbstractChannel, erp: httpx.AsyncClient
    ) -> None:
        self.partner, self.sessions, self.channel, self.erp = partner, sessions, channel, erp

    async def mapped(self, count: int, copies: int = 1) -> list[UUID]:
        """Messages in the state the processor leaves them in."""
        entries = []
        async with self.sessions.begin() as session:
            for number in range(count):
                interchange = Interchange(
                    id=uuid4(), partner_id=self.partner, control_reference=str(number),
                    sha256=uuid4().hex, archive_path="-", size=1, source_name="-",
                    source_modified=0,
                )  # fmt: skip
                session.add(interchange)
                await session.flush()
                message = Message(
                    id=uuid4(), interchange_id=interchange.id, position=1,
                    partner_id=self.partner, message_type="ORDERS",
                    document={"document_type": "order", "number": f"PO-{number}"},
                )  # fmt: skip
                record_received(session, message, "intake")
                await session.flush()
                for status in (Status.VALIDATED, Status.MAPPED):
                    change_status(session, message, status, "processor")
                    await session.flush()
                entries.append((message.id, message.version))
        for entry in entries * copies:
            await queues.publish(self.channel, queues.MAPPED, queues.DeliveryEntry(*entry))
        return [message_id for message_id, _ in entries]

    async def switch(self, **changes: object) -> None:
        (await self.erp.patch("/admin/switches", json=changes)).raise_for_status()

    async def statuses(self) -> dict[str, int]:
        query = (
            select(Message.status, func.count())
            .where(Message.partner_id == self.partner)
            .group_by(Message.status)
        )
        async with self.sessions() as session:
            return {row[0]: row[1] for row in await session.execute(query)}

    async def wait_for(self, expected: dict[str, int], timeout: float = 20) -> None:
        async def check() -> None:
            while await self.statuses() != expected:
                await asyncio.sleep(0.05)

        try:
            await asyncio.wait_for(check(), timeout)
        except TimeoutError:
            assert await self.statuses() == expected

    async def attempts(self, message_id: UUID) -> list[DeliveryAttempt]:
        query = select(DeliveryAttempt).where(DeliveryAttempt.message_id == message_id)
        async with self.sessions() as session:
            return list(await session.scalars(query.order_by(DeliveryAttempt.id)))

    async def stored(self) -> int:
        return int((await self.erp.get("/documents/count")).json()["documents"])

    async def resend(self, message_id: UUID) -> None:
        async with self.sessions.begin() as session:
            message = await session.get_one(Message, message_id, with_for_update=True)
            change_status(session, message, Status.MAPPED, "api")
        await queues.publish(
            self.channel, queues.MAPPED, queues.DeliveryEntry(message.id, message.version)
        )


@pytest.fixture
async def setup(
    settings: HubSettings, sessions: Sessions, channel: AbstractChannel, tmp_path: Path
) -> AsyncIterator[Setup]:
    partner = f"partner-{uuid4().hex[:8]}"
    async with sessions.begin() as session:
        session.add(Partner(id=partner, name="Test"))
    app = create_app(Store(tmp_path / "erp.sqlite"), random.Random(7))
    connection = await queues.connect(settings.broker_url)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://erp", timeout=1
    ) as erp:
        delivery = Delivery(sessions, erp)
        handlers = {queues.MAPPED: delivery.deliver, queues.DEAD: delivery.record_dead}
        worker = asyncio.create_task(consume(connection, handlers, workers=8, pause=0.1))
        yield Setup(partner, sessions, channel, erp)
        worker.cancel()
        await asyncio.wait([worker])
    await connection.close()


async def test_a_message_is_delivered_once(setup: Setup) -> None:
    (message_id,) = await setup.mapped(1)
    await setup.wait_for({"DELIVERED": 1})
    (attempt,) = await setup.attempts(message_id)
    assert (attempt.status_code, attempt.error) == (201, None)
    (stored,) = (await setup.erp.get("/documents")).json()
    assert stored["key"] == str(message_id)
    assert stored["document"] == {"document_type": "order", "number": "PO-0"}
    assert counted(setup, "DELIVERED") == 1


def counted(setup: Setup, status: str) -> float | None:
    labels = {"partner": setup.partner, "type": "ORDERS", "status": status}
    return REGISTRY.get_sample_value("hub_messages_total", labels)


async def test_only_messages_that_no_one_had_to_rescue_are_timed(setup: Setup) -> None:
    def timed() -> float:
        return REGISTRY.get_sample_value("hub_end_to_end_seconds_count") or 0

    before = timed()
    await setup.mapped(1)
    await setup.wait_for({"DELIVERED": 1})
    assert timed() == before + 1
    await setup.switch(refuse_numbers=["PO-0"])
    (rescued,) = await setup.mapped(1)
    await setup.wait_for({"DELIVERED": 1, "DEAD": 1})
    await setup.switch(refuse_numbers=[])
    await setup.resend(rescued)
    await setup.wait_for({"DELIVERED": 2})
    assert timed() == before + 1
    assert (counted(setup, "DELIVERED"), counted(setup, "DEAD")) == (2, 1)


async def test_with_a_third_of_all_requests_failing_everything_arrives_once(setup: Setup) -> None:
    await setup.switch(failure_rate=0.3)
    ids = await setup.mapped(100)
    async with setup.sessions() as session:  # with a limit of 4 tries, a few may give up
        await _until(lambda: _none_waiting(setup))
        dead = list(
            await session.scalars(
                select(Message.id).where(
                    Message.partner_id == setup.partner, Message.status == Status.DEAD
                )
            )
        )
    for message_id in dead:
        await setup.resend(message_id)
    await setup.switch(failure_rate=0)
    await setup.wait_for({"DELIVERED": 100})
    stored = (await setup.erp.get("/documents", params={"limit": 1000})).json()
    assert sorted(document["key"] for document in stored) == sorted(str(one) for one in ids)
    tries = [len(await setup.attempts(message_id)) for message_id in ids]
    assert sum(tries) > 120, "hardly anything failed, so nothing was tested"


async def _none_waiting(setup: Setup) -> bool:
    return "MAPPED" not in await setup.statuses()


async def _until(check: Callable[[], Awaitable[bool]]) -> None:
    async with asyncio.timeout(30):
        while not await check():
            await asyncio.sleep(0.05)


async def test_a_long_outage_ends_in_dead_and_a_resend_delivers(
    setup: Setup, settings: HubSettings
) -> None:
    await setup.switch(outage=True)
    (message_id,) = await setup.mapped(1)
    await setup.wait_for({"DEAD": 1})
    attempts = await setup.attempts(message_id)
    assert [a.status_code for a in attempts] == [503] * (settings.delivery_limit + 1)
    async with setup.sessions() as session:
        event = await session.scalar(
            select(MessageEvent).where(
                MessageEvent.message_id == message_id, MessageEvent.to_status == "DEAD"
            )
        )
    assert event is not None
    assert event.detail["reason"] == "delivery_limit"
    assert event.detail["status_code"] == 503
    await setup.switch(outage=False)
    await setup.resend(message_id)
    await setup.wait_for({"DELIVERED": 1})
    assert await setup.stored() == 1


async def test_a_refused_document_is_dead_after_one_try(setup: Setup) -> None:
    await setup.switch(refuse_numbers=["PO-1"])
    ids = await setup.mapped(3)
    await setup.wait_for({"DELIVERED": 2, "DEAD": 1})
    await asyncio.sleep(0.5)
    (attempt,) = await setup.attempts(ids[1])
    assert attempt.status_code == 422
    assert "PO-1 is refused" in (attempt.error or "")


async def test_a_slow_erp_counts_as_a_failure_and_makes_no_duplicate(setup: Setup) -> None:
    await setup.switch(latency_ms=1300)
    (message_id,) = await setup.mapped(1)
    await _until(lambda: _has_attempts(setup, message_id, 1))
    await setup.switch(latency_ms=0)
    await setup.wait_for({"DELIVERED": 1})
    first, *_ = await setup.attempts(message_id)
    assert first.status_code is None or first.status_code == 201
    assert await setup.stored() == 1


async def _has_attempts(setup: Setup, message_id: UUID, count: int) -> bool:
    return len(await setup.attempts(message_id)) >= count


async def test_repeated_queue_entries_do_no_harm(setup: Setup) -> None:
    await setup.mapped(20, copies=3)
    await setup.wait_for({"DELIVERED": 20})
    await asyncio.sleep(0.5)
    assert await setup.stored() == 20


async def test_an_old_copy_cannot_kill_a_message_that_was_sent_again(setup: Setup) -> None:
    await setup.switch(outage=True)
    (message_id,) = await setup.mapped(1)
    await setup.wait_for({"DEAD": 1})
    async with setup.sessions() as session:
        version = (await session.get_one(Message, message_id)).version
    await setup.switch(outage=False, latency_ms=600)
    await setup.resend(message_id)
    old = queues.DeliveryEntry(message_id, version - 1)
    await queues.publish(setup.channel, queues.DEAD, old)
    await queues.publish(setup.channel, queues.MAPPED, old)
    await setup.wait_for({"DELIVERED": 1})
    async with setup.sessions() as session:
        history = await session.scalars(
            select(MessageEvent.to_status)
            .where(MessageEvent.message_id == message_id)
            .order_by(MessageEvent.id)
        )
        assert list(history)[-3:] == ["DEAD", "MAPPED", "DELIVERED"]


async def test_trouble_with_our_own_database_uses_up_no_tries(
    setup: Setup, monkeypatch: pytest.MonkeyPatch
) -> None:
    real, calls = Delivery._save, 0

    async def broken(*args: object) -> None:
        nonlocal calls
        calls += 1
        if calls <= 8:  # twice the delivery limit
            raise ConnectionError("the database is away")
        await real(*args)  # type: ignore[arg-type]

    monkeypatch.setattr(Delivery, "_save", broken)
    await setup.mapped(1)
    await setup.wait_for({"DELIVERED": 1})
    assert calls == 9
    assert await setup.stored() == 1
