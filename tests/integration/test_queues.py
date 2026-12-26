"""What RabbitMQ really does with messages that are handed back. The services rely on it."""

import asyncio
import time
from itertools import pairwise

from aio_pika.abc import AbstractChannel, AbstractIncomingMessage

from hub_common import queues
from hub_common.settings import HubSettings
from tests.integration.conftest import drain


async def next_message(channel: AbstractChannel, name: str) -> AbstractIncomingMessage:
    queue = await channel.get_queue(name)
    while True:
        if message := await queue.get(fail=False):
            return message
        await asyncio.sleep(0.02)


async def test_failed_deliveries_wait_longer_each_time_and_then_end_in_dead(
    channel: AbstractChannel, settings: HubSettings
) -> None:
    await queues.publish(channel, queues.MAPPED, {"message_id": "1"})
    times = []
    for failed in range(settings.delivery_limit + 1):
        message = await asyncio.wait_for(next_message(channel, queues.MAPPED), 5)
        times.append(time.monotonic())
        assert queues.failed_tries(message) == failed
        await message.reject(requeue=True)
    dead = await asyncio.wait_for(next_message(channel, queues.DEAD), 5)
    assert queues.read(dead) == {"message_id": "1"}
    await dead.ack()
    waits = [later - earlier for earlier, later in pairwise(times)]
    for wait, expected in zip(waits, [0.1, 0.2, 0.3, 0.3], strict=True):
        assert expected - 0.02 <= wait < expected + 0.3


async def test_a_permanent_failure_goes_straight_to_dead(channel: AbstractChannel) -> None:
    await queues.publish(channel, queues.MAPPED, {"message_id": "2"})
    message = await asyncio.wait_for(next_message(channel, queues.MAPPED), 5)
    await message.reject(requeue=False)
    dead = await asyncio.wait_for(next_message(channel, queues.DEAD), 5)
    await dead.ack()


async def test_trouble_on_our_side_never_uses_up_the_tries(channel: AbstractChannel) -> None:
    await queues.publish(channel, queues.RECEIVED, {"interchange_id": "3"})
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
    await queues.publish(channel, queues.RECEIVED, {"interchange_id": "4"})
    crashes = 0
    while not (aside := await drain(channel, queues.POISON)):
        assert crashes < 30
        connection = await queues.connect(settings.broker_url)
        queue = await (await connection.channel()).get_queue(queues.RECEIVED)
        if await queue.get(fail=False):
            crashes += 1
        await connection.close()  # without an answer, like a crash
        await asyncio.sleep(0.12)
    assert aside == [{"interchange_id": "4"}]
    assert crashes == 21
