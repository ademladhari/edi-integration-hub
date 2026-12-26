"""What every background service does at start and end: logging, metrics, health, signals."""

import asyncio
import logging
import signal
import time
from collections.abc import Callable, Coroutine
from typing import Any

from prometheus_client import Gauge, start_http_server

ALIVE = Gauge(
    "hub_worker_alive_timestamp_seconds", "When the service last did its work without trouble"
)

log = logging.getLogger(__name__)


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
