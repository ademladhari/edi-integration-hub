"""Starts the outbound service: `python -m hub_outbound`."""

import asyncio
import logging

import httpx
from sqlalchemy.exc import SQLAlchemyError

from edi_core import load_directory
from hub_common import metrics
from hub_common.archive import Archive
from hub_common.db import connect
from hub_common.lifecycle import Status
from hub_common.partners import read_partners
from hub_common.settings import HubSettings, SftpSettings
from hub_common.sftp import Accounts
from hub_common.worker import report_alive, run_worker
from hub_outbound.service import Outbound, report_limits

log = logging.getLogger(__name__)


class Settings(HubSettings):
    erp_url: str
    erp_timeout_seconds: float = 10
    poll_seconds: float = 2


async def work(settings: Settings) -> None:
    accounts = Accounts(SftpSettings())
    engine, sessions = connect(settings.database_url)
    timeout = httpx.Timeout(settings.erp_timeout_seconds)
    statuses = (Status.CREATED, Status.VALIDATED, Status.SENT, Status.FAILED)
    try:
        async with httpx.AsyncClient(base_url=settings.erp_url, timeout=timeout) as erp:
            outbound = Outbound(
                sessions,
                erp,
                Archive(settings.archive),
                accounts.open,
                load_directory(settings.specs),
                settings.mappings,
            )
            while True:
                partners, _ = read_partners(settings.mappings)
                metrics.prepare_outbound((partner.id for partner in partners), statuses)
                report_limits(partners)
                more = False
                try:
                    more = await outbound.run_once()
                except (SQLAlchemyError, OSError):
                    log.exception("this round failed, the next one carries on")
                else:
                    report_alive()
                if not more:
                    await asyncio.sleep(settings.poll_seconds)
    finally:
        await accounts.close()
        await engine.dispose()


if __name__ == "__main__":
    made = Settings()
    run_worker(lambda: work(made), made.metrics_port)
