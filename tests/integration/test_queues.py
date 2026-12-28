"""What RabbitMQ really does with messages that are handed back. The services rely on it."""

import asyncio
import time
from itertools import pairwise
from uuid import uuid4

from aio_pika import Message
from aio_pika.abc import AbstractChannel, AbstractIncomingMessage

from hub_common import queues
from hub_common.settings import HubSettings
from hub_common.worker import consume, is_listening
from tests.integration.conftest import drain

FILE = queues.FileEntry(uuid4())
DELIVERY = queues.DeliveryEntry(uuid4(), 3)


async def next_message(channel: AbstractChannel, name: str) -> AbstractIncomingMessage:
    queue = await channel.get_queue(name)
    while True:
        if message := await queue.get(fail=False):
            return message
        await asyncio.sleep(0.02)


async def test_failed_deliveries_wait_longer_each_time_and_then_end_in_dead(
    channel: AbstractChannel, settings: HubSettings
) -> None:
    await queues.publish(channel, queues.MAPPED, DELIVERY)
    times = []
    for failed in range(settings.delivery_limit + 1):
        message = await asyncio.wait_for(next_message(channel, queues.MAPPED), 5)
        times.append(time.monotonic())
        assert queues.failed_tries(message) == failed
        await message.reject(requeue=True)
    dead = await asyncio.wait_for(next_message(channel, queues.DEAD), 5)
    assert queues.DeliveryEntry.read(dead) == DELIVERY
    await dead.ack()
    waits = [later - earlier for earlier, later in pairwise(times)]
    for wait, expected in zip(waits, [0.1, 0.2, 0.3, 0.3], strict=True):
        assert expected - 0.02 <= wait < expected + 0.3


async def test_a_permanent_failure_goes_straight_to_dead(channel: AbstractChannel) -> None:
    await queues.publish(channel, queues.MAPPED, DELIVERY)
    message = await asyncio.wait_for(next_message(channel, queues.MAPPED), 5)
    await message.reject(requeue=False)
    dead = await asyncio.wait_for(next_message(channel, queues.DEAD), 5)
    await dead.ack()


async def test_trouble_on_our_side_never_uses_up_the_tries(channel: AbstractChannel) -> None:
    await queues.publish(channel, queues.RECEIVED, FILE)
    start = time.monotonic()
    for _ in range(25):  # more than RabbitMQ's own limit of 20
        message = await asyncio.wait_for(next_message(channel, queues.RECEIVED), 5)
        await message.nack(requeue=True)
    assert time.monotonic() - start > 24 * 0.1 * 0.9, "it should wait between the tries"
    assert await asyncio.wait_for(next_message(channel, queues.RECEIVED), 5)
    assert await drain(channel, queues.POISON) == []


async def test_a_message_that_keeps_crashing_its_consumer_is_set_aside(
    channel: AbstractChannel, settings: HubSettings
) -> None:
    await queues.publish(channel, queues.RECEIVED, FILE)
    crashes = 0
    while not (aside := await drain(channel, queues.POISON)):
        assert crashes < 30
        connection = await queues.connect(settings.broker_url)
        queue = await (await connection.channel()).get_queue(queues.RECEIVED)
        if await queue.get(fail=False):
            crashes += 1
        await connection.close()  # without an answer, like a crash
        await asyncio.sleep(0.12)
    assert aside == [FILE.body()]
    assert crashes == 21


async def test_an_entry_that_cannot_be_read_is_set_aside(
    channel: AbstractChannel, settings: HubSettings
) -> None:
    """Otherwise it would be tried forever, and hold up the entries behind it."""
    for body in (b"", b"[]", b'{"interchange_id": "x"}', b'{"other": 1}'):
        await channel.default_exchange.publish(Message(body), queues.RECEIVED)
    await queues.publish(channel, queues.RECEIVED, FILE)
    handled = asyncio.Event()

    async def handle(message: AbstractIncomingMessage) -> None:
        assert queues.FileEntry.read(message) == FILE
        await message.ack()
        handled.set()

    connection = await queues.connect(settings.broker_url)
    worker = asyncio.create_task(consume(connection, {queues.RECEIVED: handle}, workers=1))
    await asyncio.wait_for(handled.wait(), 5)
    worker.cancel()
    await asyncio.wait([worker])
    await connection.close()
    queue = await channel.get_queue(queues.POISON)
    for _ in range(4):
        await (await asyncio.wait_for(next_message(channel, queue.name), 5)).ack()


async def test_a_consumer_goes_on_after_the_connection_broke(
    channel: AbstractChannel, settings: HubSettings
) -> None:
    """Found by failure test 4: after a restart of the broker, the services were connected again,
    but listened to nothing, and still said that they were healthy."""
    handled: asyncio.Queue[queues.FileEntry] = asyncio.Queue()

    async def handle(message: AbstractIncomingMessage) -> None:
        await message.ack()
        handled.put_nowait(queues.FileEntry.read(message))

    connection = await queues.connect(settings.broker_url)
    worker = asyncio.create_task(consume(connection, {queues.RECEIVED: handle}, workers=1))
    await queues.publish(channel, queues.RECEIVED, FILE)
    await asyncio.wait_for(handled.get(), 5)
    for _ in range(2):  # it also has to survive the second time
        assert connection.transport
        await connection.transport.connection.close(ConnectionError("the broker is gone"))
        await queues.publish(channel, queues.RECEIVED, FILE)
        assert await asyncio.wait_for(handled.get(), 10) == FILE
    worker.cancel()
    await asyncio.wait([worker])
    await connection.close()


async def test_a_worker_is_only_alive_while_it_listens(
    channel: AbstractChannel, settings: HubSettings
) -> None:
    connection = await queues.connect(settings.broker_url)
    own = await connection.channel()
    queue = await own.get_queue(queues.RECEIVED)
    assert not await is_listening([queue]), "connected, but nobody listens"

    async def handle(message: AbstractIncomingMessage) -> None:
        await message.ack()

    tag = await queue.consume(handle)
    assert await is_listening([queue])
    assert not await is_listening([queue, await own.get_queue(queues.DEAD)]), "only to one of two"
    await queue.cancel(tag)
    assert not await is_listening([queue])
    await connection.close()
    assert not await is_listening([queue]), "no connection"
