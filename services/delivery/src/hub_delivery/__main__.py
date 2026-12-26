"""Starts the delivery service: `python -m hub_delivery`."""

import httpx

from hub_common import metrics, queues
from hub_common.db import connect
from hub_common.lifecycle import Status
from hub_common.partners import read_partners
from hub_common.settings import HubSettings
from hub_common.worker import consume, run_worker
from hub_delivery.service import ATTEMPTS, Delivery, Result


class Settings(HubSettings):
    erp_url: str
    erp_timeout_seconds: float = 10
    workers: int = 8
    """Messages that are delivered at the same time."""


async def work(settings: Settings) -> None:
    partners, _ = read_partners(settings.mappings)
    metrics.prepare((partner.id for partner in partners), (Status.DELIVERED, Status.DEAD))
    for partner in partners:
        for result in Result:
            ATTEMPTS.labels(partner.id, result)
    engine, sessions = connect(settings.database_url)
    connection = await queues.connect(settings.broker_url)
    timeout = httpx.Timeout(settings.erp_timeout_seconds)
    try:
        async with httpx.AsyncClient(base_url=settings.erp_url, timeout=timeout) as erp:
            await queues.declare(await connection.channel(), settings)
            delivery = Delivery(sessions, erp)
            handlers = {queues.MAPPED: delivery.deliver, queues.DEAD: delivery.record_dead}
            # A nack on edi.mapped is repeated without any wait (see hub_common.queues), so if
            # our own database is away, the pause must come from here.
            await consume(connection, handlers, settings.workers, pause=settings.retry_seconds)
    finally:
        await connection.close()
        await engine.dispose()


if __name__ == "__main__":
    made = Settings()
    run_worker(lambda: work(made), made.metrics_port)
