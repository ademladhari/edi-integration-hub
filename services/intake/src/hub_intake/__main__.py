"""Starts the intake service: `python -m hub_intake`."""

import asyncio

from hub_common import queues
from hub_common.archive import Archive
from hub_common.db import connect
from hub_common.partners import read_partners, save_partners
from hub_common.settings import HubSettings, SftpSettings
from hub_common.sftp import open_account
from hub_common.worker import report_alive, run_worker
from hub_intake.service import Intake


class Settings(HubSettings):
    poll_seconds: float = 2
    max_file_bytes: int = 20_000_000


async def work(settings: Settings) -> None:
    sftp = SftpSettings()
    engine, sessions = connect(settings.database_url)
    connection = await queues.connect(settings.broker_url)
    try:
        channel = await connection.channel(publisher_confirms=True)
        await queues.declare(channel, settings)
        intake = Intake(
            sessions,
            channel,
            Archive(settings.archive),
            lambda partner: open_account(sftp, partner),
            settings.max_file_bytes,
        )
        while True:
            # Read the folders every time, so a new partner is picked up without a restart.
            partners = read_partners(settings.mappings)
            async with sessions.begin() as session:
                await save_partners(session, partners)
            if await intake.poll([partner.id for partner in partners if partner.active]):
                report_alive()
            await asyncio.sleep(settings.poll_seconds)
    finally:
        await connection.close()
        await engine.dispose()


if __name__ == "__main__":
    made = Settings()
    run_worker(lambda: work(made), made.metrics_port)
