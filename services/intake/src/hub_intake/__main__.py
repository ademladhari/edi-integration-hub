"""Starts the intake service: `python -m hub_intake`."""

import asyncio
import logging

from hub_common import metrics, queues
from hub_common.archive import Archive
from hub_common.db import connect
from hub_common.lifecycle import Status
from hub_common.partners import read_partners, save_partners
from hub_common.settings import HubSettings, SftpSettings
from hub_common.sftp import Accounts
from hub_common.worker import report_alive, run_worker
from hub_intake.service import Intake, report_disk, report_partners

log = logging.getLogger(__name__)


class Settings(HubSettings):
    poll_seconds: float = 2
    max_file_bytes: int = 20_000_000


async def work(settings: Settings) -> None:
    accounts = Accounts(SftpSettings())
    engine, sessions = connect(settings.database_url)
    connection = await queues.connect(settings.broker_url)
    try:
        channel = await connection.channel(publisher_confirms=True)
        await queues.declare(channel, settings)
        archive = Archive(settings.archive)
        intake = Intake(
            sessions,
            channel,
            archive,
            accounts.open,
            settings.max_file_bytes,
        )
        known_problems: dict[str, str] = {}
        while True:
            # Read the folders every time, so a new partner is picked up without a restart.
            partners, broken = read_partners(settings.mappings)
            for name, problem in broken.items():
                if known_problems.get(name) != problem:  # say it once, not every two seconds
                    log.error("%s: files stay in the inbox until this is fixed: %s", name, problem)
            known_problems = broken
            metrics.prepare((p.id for p in partners), (Status.RECEIVED, Status.DUPLICATE))
            report_partners(partners, broken)
            report_disk(archive)
            async with sessions.begin() as session:
                await save_partners(session, partners, broken)
            if await intake.poll([partner.id for partner in partners if partner.active]):
                report_alive()
            await asyncio.sleep(settings.poll_seconds)
    finally:
        await accounts.close()
        await connection.close()
        await engine.dispose()


if __name__ == "__main__":
    made = Settings()
    run_worker(lambda: work(made), made.metrics_port)
