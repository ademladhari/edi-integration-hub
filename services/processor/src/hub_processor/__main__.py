"""Starts the processor service: `python -m hub_processor`."""

from aio_pika.abc import AbstractIncomingMessage

from edi_core import load_directory
from hub_common import metrics, queues
from hub_common.archive import Archive
from hub_common.db import connect
from hub_common.lifecycle import Status
from hub_common.partners import read_partners
from hub_common.settings import HubSettings, SftpSettings
from hub_common.sftp import Accounts
from hub_common.worker import consume, run_worker
from hub_processor.service import Processor


class Settings(HubSettings):
    workers: int = 4
    """Files that are processed at the same time."""


async def work(settings: Settings) -> None:
    accounts = Accounts(SftpSettings())
    partners, _ = read_partners(settings.mappings)
    names = [partner.id for partner in partners]
    results = (Status.VALIDATED, Status.REJECTED, Status.MAPPED, Status.FAILED, Status.MATCHED)
    metrics.prepare(names, results)
    metrics.prepare_outbound(names, (Status.ACKNOWLEDGED, Status.REJECTED))
    engine, sessions = connect(settings.database_url)
    connection = await queues.connect(settings.broker_url)
    try:
        channel = await connection.channel(publisher_confirms=True)
        await queues.declare(channel, settings)
        processor = Processor(
            sessions,
            channel,
            Archive(settings.archive),
            accounts.open,
            load_directory(settings.specs),
            settings.mappings,
        )

        async def handle(message: AbstractIncomingMessage) -> None:
            await processor.process(queues.FileEntry.read(message).interchange_id)
            await message.ack()

        await consume(connection, {queues.RECEIVED: handle}, settings.workers)
    finally:
        await accounts.close()
        await connection.close()
        await engine.dispose()


if __name__ == "__main__":
    made = Settings()
    run_worker(lambda: work(made), made.metrics_port)
