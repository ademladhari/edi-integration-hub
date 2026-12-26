"""Collects files from the partners' inboxes.

For each file: store it in the archive, record it in the database, tell the processor, and only
then move it out of the inbox. A crash at any point leaves the file in the inbox, so it is seen
again. The file's name and time then tell apart "the same file, not finished yet" (carry on) from
"the same content sent once more" (a duplicate).
"""

import asyncio
import hashlib
import logging
from collections.abc import Collection
from datetime import UTC, datetime
from pathlib import PurePosixPath
from uuid import UUID, uuid4

from aio_pika.abc import AbstractChannel
from prometheus_client import Counter, Gauge
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from edi_core import read_header
from hub_common import queues
from hub_common.archive import Archive
from hub_common.db import Sessions
from hub_common.lifecycle import Status, change_status, record_received
from hub_common.models import Interchange, Message
from hub_common.partners import PartnerFolder
from hub_common.sftp import OpenAccount, PartnerFiles, RemoteFile
from hub_common.text import storable

SERVICE = "intake"
POLLS = Counter(
    "hub_sftp_polls_total",
    "Looks into a partner's inbox. Failed ones include partners whose partner.yaml is broken",
    ["partner", "result"],
)
SILENCE_LIMIT = Gauge(
    "hub_partner_silence_limit_seconds",
    "How long a partner may send nothing, from silent_after_hours in partner.yaml",
    ["partner"],
)
DISK_SIZE = Gauge("hub_archive_disk_size_bytes", "Size of the disk that holds the archive")
DISK_FREE = Gauge("hub_archive_disk_free_bytes", "Free space on the disk that holds the archive")

log = logging.getLogger(__name__)


_with_limit: set[str] = set()


def report_partners(partners: list[PartnerFolder], broken: Collection[str]) -> None:
    """Metrics about the partner folders, as they are now."""
    limits = {p.id: p.silent_after_hours for p in partners if p.active and p.silent_after_hours}
    for name, hours in limits.items():
        SILENCE_LIMIT.labels(name).set(hours * 3600)
    # Not clear() and then set: Prometheus may ask at any moment, also between the two.
    for name in _with_limit - limits.keys():
        SILENCE_LIMIT.remove(name)
    _with_limit.clear()
    _with_limit.update(limits)
    for partner in partners:
        POLLS.labels(partner.id, "failed")  # starts at 0, so the first failure is an increase
    for name in broken:
        POLLS.labels(name, "failed").inc()  # nobody collects their files


def report_disk(archive: Archive) -> None:
    size, free = archive.space()
    DISK_SIZE.set(size)
    DISK_FREE.set(free)


class Intake:
    def __init__(
        self,
        sessions: Sessions,
        channel: AbstractChannel,
        archive: Archive,
        open_account: OpenAccount,
        max_file_bytes: int,
    ) -> None:
        self._sessions = sessions
        self._channel = channel
        self._archive = archive
        self._open_account = open_account
        self._max_file_bytes = max_file_bytes

    async def poll(self, partners: list[str]) -> bool:
        """Look into every inbox once. False if none of them could be read."""
        results = await asyncio.gather(*(self._poll_partner(partner) for partner in partners))
        return any(results) or not partners

    async def _poll_partner(self, partner: str) -> bool:
        """Trouble with one partner, or with one file, must not hold up the others."""
        try:
            async with self._open_account(partner) as files:
                for file in await files.finished_files():
                    try:
                        await self.collect(partner, files, file)
                    except Exception:
                        log.exception("%s: %r failed, it stays in the inbox", partner, file.name)
        except Exception as error:
            log.warning("%s: can't read the inbox: %r", partner, error)
            POLLS.labels(partner, "failed").inc()
            return False
        POLLS.labels(partner, "ok").inc()
        return True

    async def collect(self, partner: str, files: PartnerFiles, file: RemoteFile) -> None:
        """Take over one file. Every step can be repeated without harm."""
        if file.size > self._max_file_bytes:
            log.error("%s: %r is too large (%d bytes), ignored", partner, file.name, file.size)
            return
        data = await files.read(file)
        sha256 = hashlib.sha256(data).hexdigest()
        path = await asyncio.to_thread(self._archive.store, partner, sha256, data)

        async with self._sessions.begin() as session:
            interchange, message = await self._record(session, partner, file, data, sha256, path)
        if message.status == Status.RECEIVED:
            await queues.publish(self._channel, queues.RECEIVED, queues.FileEntry(interchange.id))

        name = PurePosixPath(file.name)
        await files.move_to_processed(file, f"{name.stem}.{str(interchange.id)[:8]}{name.suffix}")
        async with self._sessions.begin() as session:
            row = await session.get_one(Interchange, interchange.id)
            row.collected_at = datetime.now(UTC)
        log.info("%s: %r is %s as %s", partner, file.name, message.status, interchange.id)

    async def _record(
        self,
        session: AsyncSession,
        partner: str,
        file: RemoteFile,
        data: bytes,
        sha256: str,
        path: str,
    ) -> tuple[Interchange, Message]:
        source_name = storable(file.name)
        unfinished = await session.scalar(
            select(Interchange)
            .where(
                Interchange.partner_id == partner,
                Interchange.sha256 == sha256,
                Interchange.source_name == source_name,
                Interchange.source_modified == file.modified,
                Interchange.collected_at.is_(None),
            )
            .limit(1)
        )
        if unfinished:
            log.info("%s: carrying on with %r after an interruption", partner, file.name)
            message = await session.scalar(
                select(Message).where(
                    Message.interchange_id == unfinished.id, Message.position == 1
                )
            )
            assert message is not None  # both are always written in one transaction
            return unfinished, message

        header = read_header(data)
        values = {
            "id": uuid4(),
            "partner_id": partner,
            "direction": "in",
            "control_reference": storable(header.value(5)) if header else "",
            "sha256": sha256,
            "archive_path": path,
            "size": len(data),
            "source_name": source_name,
            "source_modified": file.modified,
        }
        # The unique key decides whether this is the original, even if two copies race.
        original = await session.scalar(
            insert(Interchange).values(values).on_conflict_do_nothing().returning(Interchange.id)
        )
        if original is None:
            values["duplicate_of"] = await session.scalar(
                select(Interchange.id).where(
                    Interchange.partner_id == partner,
                    Interchange.direction == "in",
                    Interchange.control_reference == values["control_reference"],
                    Interchange.sha256 == sha256,
                    Interchange.duplicate_of.is_(None),
                )
            )
            await session.execute(insert(Interchange).values(values))
        interchange = await session.get_one(Interchange, values["id"])
        message = Message(id=uuid4(), interchange_id=interchange.id, position=1, partner_id=partner)
        record_received(session, message, SERVICE)
        if interchange.duplicate_of:
            await self._describe_like_original(session, message, interchange.duplicate_of)
            detail = {"original": str(interchange.duplicate_of)}
            await session.flush()
            change_status(session, message, Status.DUPLICATE, SERVICE, detail)
        return interchange, message

    async def _describe_like_original(
        self, session: AsyncSession, copy: Message, original: UUID
    ) -> None:
        """So that a search for the order number finds the copy too. If the original isn't
        processed yet, the processor fills this in."""
        message = await session.scalar(
            select(Message).where(Message.interchange_id == original, Message.position == 1)
        )
        if message:
            copy.message_type = message.message_type
            copy.reference = message.reference
            copy.document_number = message.document_number
            copy.order_number = message.order_number
