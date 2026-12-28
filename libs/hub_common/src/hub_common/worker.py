"""What every background service does at start and end: logging, metrics, health, signals."""

import asyncio
import logging
import signal
import time
from collections.abc import Callable, Coroutine, Mapping, Sequence
from contextlib import suppress
from typing import Any

from aio_pika.abc import AbstractConnection, AbstractIncomingMessage, AbstractQueue
from aio_pika.exceptions import AMQPError, ChannelInvalidStateError
from prometheus_client import Gauge, start_http_server

from hub_common.queues import Unreadable

ALIVE = Gauge(
    "hub_worker_alive_timestamp_seconds", "When the service last did its work without trouble"
)

log = logging.getLogger(__name__)

type Handler = Callable[[AbstractIncomingMessage], Coroutine[Any, Any, None]]
"""Does the work for one queue message, and acknowledges it once the result is saved."""


def configure_logging() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    for noisy in ("aio_pika", "aiormq", "httpx"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def report_alive() -> None:
    """Say that the service works. The container's health check looks at how long ago that was."""
    ALIVE.set(time.time())


def run_worker(work: Callable[[], Coroutine[Any, Any, None]], metrics_port: int) -> None:
    """Run until the work ends or the container is stopped."""
    configure_logging()
    start_http_server(metrics_port)
    asyncio.run(_until_stopped(work))


async def _until_stopped(work: Callable[[], Coroutine[Any, Any, None]]) -> None:
    task = asyncio.create_task(work())
    for name in (signal.SIGTERM, signal.SIGINT):
        asyncio.get_running_loop().add_signal_handler(name, task.cancel)
    try:
        await task
    except asyncio.CancelledError:
        log.info("stopped")


async def is_listening(listened_to: Sequence[AbstractQueue]) -> bool:
    """Whether RabbitMQ says that each queue has a consumer. Being connected isn't enough."""
    # In tasks of their own: a connection that breaks may cancel whoever waits for its answer.
    asked = [asyncio.create_task(queue.declare()) for queue in listened_to]
    _, late = await asyncio.wait(asked, timeout=5)
    for task in late:
        task.cancel()
    return not late and all(
        not (task.cancelled() or task.exception()) and task.result().consumer_count
        for task in asked
    )


async def consume(
    connection: AbstractConnection,
    handlers: Mapping[str, Handler],
    workers: int,
    pause: float = 0,
) -> None:
    """Handle messages from some queues, up to `workers` at a time from each. Runs forever.

    If a handler fails, the trouble is on our side: the message goes back and is tried again at
    a steady pace. `pause` adds a wait here, for queues without one of their own. Results that
    are an answer, such as a refused order, are not failures.
    """

    def guarded(handle: Handler) -> Handler:
        async def run(message: AbstractIncomingMessage) -> None:
            try:
                await handle(message)
            except Unreadable as error:
                log.error("unreadable, set aside: %s (%s)", message.body[:100], error)
                await message.reject(requeue=False)
            except Exception:
                log.exception("message %s failed, it will be tried again", message.body[:100])
                await asyncio.sleep(pause)
                # If the connection is gone, RabbitMQ hands the message out again by itself.
                with suppress(AMQPError, ChannelInvalidStateError):
                    await message.nack(requeue=True)

        return run

    channel = await connection.channel()
    # RabbitMQ sends no more than this many unfinished messages, so others get their share.
    await channel.set_qos(prefetch_count=workers)
    # get_queue(ensure=False) would work too, until the first lost connection: the library then
    # doesn't know the queue, and connects again without listening to it.
    listened_to = [await channel.get_queue(name) for name in handlers]
    for queue in listened_to:
        await queue.consume(guarded(handlers[queue.name]))
    while True:
        if await is_listening(listened_to):
            report_alive()
        await asyncio.sleep(5)
