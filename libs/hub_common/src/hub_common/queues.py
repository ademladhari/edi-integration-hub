"""The queues between the services, and how a message is handed back when something fails.

    edi.received   a file was stored, for the processor
    edi.mapped     a message is ready for the ERP, for the delivery service
    edi.dead       delivery was given up, for the delivery service to record
    edi.poison     crashed its consumer again and again, for a person to look at

All are quorum queues, which survive a crash of the broker. RabbitMQ delays every retry itself.
Over AMQP 0.9.1 there are two ways to hand a message back, and they differ on purpose (measured,
see step 10 in docs/decisions.md):

    reject(requeue=True)   counts as a failed try: the wait grows, and after the delivery limit
                           the message is dead-lettered. For answers of the ERP.
    nack(requeue=True)     doesn't count: it is repeated at a steady pace, forever. For trouble
                           on our side, such as a database that is briefly away.
"""

import asyncio
import json
import logging
from collections.abc import Mapping
from typing import Any

from aio_pika import DeliveryMode, Message, connect_robust
from aio_pika.abc import AbstractChannel, AbstractIncomingMessage, AbstractRobustConnection
from aio_pika.exceptions import AMQPConnectionError

from hub_common.settings import HubSettings

RECEIVED = "edi.received"
MAPPED = "edi.mapped"
DEAD = "edi.dead"
POISON = "edi.poison"

log = logging.getLogger(__name__)


async def connect(url: str) -> AbstractRobustConnection:
    """Connect, and wait for a broker that is still starting."""
    while True:
        try:
            return await connect_robust(url, reconnect_interval=2)
        except (AMQPConnectionError, OSError) as error:
            log.warning("no broker yet: %s", error)
            await asyncio.sleep(2)


async def declare(channel: AbstractChannel, settings: HubSettings) -> None:
    """Create the queues. Safe to repeat: every service does it at start."""
    wait, longest = int(settings.retry_seconds * 1000), int(settings.retry_max_seconds * 1000)
    steady = {"x-delayed-retry-type": "all", "x-delayed-retry-min": wait}
    growing = {
        "x-delayed-retry-type": "failed",
        "x-delayed-retry-min": wait,
        "x-delayed-retry-max": max(wait, longest),
        "x-delivery-limit": settings.delivery_limit,
    }
    await _declare(channel, POISON, {})
    await _declare(channel, DEAD, {**steady, **_dead_letter_to(POISON)})
    await _declare(channel, RECEIVED, {**steady, **_dead_letter_to(POISON)})
    await _declare(channel, MAPPED, {**growing, **_dead_letter_to(DEAD)})


def _dead_letter_to(queue: str) -> dict[str, Any]:
    """Move messages there at least once: the original goes only after the copy is safe."""
    return {
        "x-dead-letter-exchange": "",
        "x-dead-letter-routing-key": queue,
        "x-dead-letter-strategy": "at-least-once",
        "x-overflow": "reject-publish",  # required by at-least-once
    }


async def _declare(channel: AbstractChannel, name: str, arguments: Mapping[str, Any]) -> None:
    await channel.declare_queue(
        name, durable=True, arguments={"x-queue-type": "quorum", **arguments}
    )


async def publish(channel: AbstractChannel, queue: str, body: Mapping[str, str]) -> None:
    """Put a message in a queue. Returns once the broker has confirmed that it is safe."""
    message = Message(
        json.dumps(body).encode(),
        content_type="application/json",
        delivery_mode=DeliveryMode.PERSISTENT,
    )
    await channel.default_exchange.publish(message, queue, mandatory=True)


def read(message: AbstractIncomingMessage) -> dict[str, str]:
    """The body that `publish` wrote."""
    body: dict[str, str] = json.loads(message.body)
    return body


def failed_tries(message: AbstractIncomingMessage) -> int:
    """How often delivery has failed before this try."""
    count = message.headers.get("x-delivery-count") or 0
    return int(str(count))
