"""Sends the ERP's answers to orders back to the partners.

Every two seconds, three steps. Each one saves its result before the next begins, so after a crash
the service carries on where it stopped:

    1. collect    ask the ERP for new answers       -> CREATED, then tell the ERP that we have them
    2. prepare    build the file and check it        CREATED -> VALIDATED, or FAILED
    3. send       put it in the partner's outbox     VALIDATED -> SENT

The rest is up to the partner: their CONTRL comes in through the inbox like every other file, and
the processor turns SENT into ACKNOWLEDGED or REJECTED.

An answer that the ERP offers twice is recognised by its id. A file can reach the outbox twice if
the service stops between the upload and saving SENT. It is then the same file with the same
control reference, which is how the partner recognises it.
"""

import asyncio
import hashlib
import logging
from collections import defaultdict
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import httpx
from prometheus_client import Gauge
from pydantic import BaseModel, TypeAdapter
from sqlalchemy import select

from edi_core import Directory, read_header
from edi_mapping import MappingError, load_outbound_mapping, outbound_path
from hub_common.archive import Archive
from hub_common.checking import issue_as_json, next_reference, partner_rules
from hub_common.db import Sessions
from hub_common.lifecycle import Status, change_status, record_created
from hub_common.models import Interchange, Message
from hub_common.partners import PartnerFolder
from hub_common.sftp import OpenAccount
from hub_common.text import storable
from hub_outbound.compose import MESSAGE_REFERENCE, InvalidOutput, compose

SERVICE = "outbound"
MESSAGE_TYPE = "ORDRSP"
CONFIRM_LIMIT = Gauge(
    "hub_partner_confirm_limit_seconds",
    "How long a partner may take to confirm our message, from confirm_within_hours in partner.yaml",
    ["partner"],
)

log = logging.getLogger(__name__)

_with_limit: set[str] = set()


def report_limits(partners: Iterable[PartnerFolder]) -> None:
    limits = {p.id: p.confirm_within_hours for p in partners if p.active and p.confirm_within_hours}
    for name, hours in limits.items():
        CONFIRM_LIMIT.labels(name).set(hours * 3600)
    for name in _with_limit - limits.keys():
        CONFIRM_LIMIT.remove(name)
    _with_limit.clear()
    _with_limit.update(limits)


class ErpAnswer(BaseModel):
    """One order response, as the ERP hands it out."""

    id: UUID
    order_key: str
    """The idempotency key that came with the order. For us, that is the order's message id."""
    document: dict[str, Any]


ANSWERS = TypeAdapter(list[ErpAnswer])


class Outbound:
    def __init__(
        self,
        sessions: Sessions,
        erp: httpx.AsyncClient,
        archive: Archive,
        open_account: OpenAccount,
        directory: Directory,
        mappings: Path,
        batch: int = 100,
    ) -> None:
        self._sessions = sessions
        self._erp = erp
        self._archive = archive
        self._open_account = open_account
        self._directory = directory
        self._mappings = mappings
        self._batch = batch

    async def run_once(self) -> bool:
        """All three steps. True if there may be more to do right away."""
        collected = await self.collect()
        await self.prepare()
        await self.send()
        return collected == self._batch

    # --- 1. Collect -------------------------------------------------------------------------

    async def collect(self) -> int:
        """Take over what the ERP has. An unreachable ERP must not hold up the other steps."""
        try:
            response = await self._erp.get("/order-responses", params={"limit": self._batch})
            response.raise_for_status()
            answers = ANSWERS.validate_json(response.content)
        except (httpx.HTTPError, ValueError) as error:
            log.warning("no order responses from the ERP: %r", error)
            return 0
        if not answers:
            return 0
        for answer in answers:
            await self._store(answer)
        # Only now that all of them are saved. If this gets lost, we get them again.
        try:
            taken = {"ids": [str(answer.id) for answer in answers]}
            (await self._erp.post("/order-responses/taken", json=taken)).raise_for_status()
        except httpx.HTTPError as error:
            log.warning("the ERP doesn't know yet that we have %d answers: %r", len(answers), error)
            return 0
        return len(answers)

    async def _store(self, answer: ErpAnswer) -> None:
        async with self._sessions.begin() as session:
            if await session.get(Message, answer.id):
                return
            order = await session.get(Message, key) if (key := _uuid(answer.order_key)) else None
            if order is None:
                log.error("order response %s is for %r, unknown", answer.id, answer.order_key)
                return
            partner = order.partner_id
            if not outbound_path(self._mappings / "partners" / partner, MESSAGE_TYPE).exists():
                log.info("%s: gets no %s, there is no template", partner, MESSAGE_TYPE)
                return
            reference = await next_reference(session)
            interchange = Interchange(
                id=uuid4(),
                partner_id=partner,
                direction="out",
                control_reference=reference,
                sha256="",  # there is no file yet
                archive_path="",
                size=0,
                source_name=_file_name(reference),
                source_modified=0,
            )
            session.add(interchange)
            await session.flush()
            message = Message(
                id=answer.id,
                interchange_id=interchange.id,
                position=1,
                partner_id=partner,
                message_type=MESSAGE_TYPE,
                reference=MESSAGE_REFERENCE,
                document_number=storable(str(answer.document.get("number", ""))),
                order_number=order.order_number,
                answers=order.id,
                document=answer.document,
            )
            record_created(session, message, SERVICE)

    # --- 2. Prepare -------------------------------------------------------------------------

    async def prepare(self) -> None:
        for message_id, _ in await self._waiting(Status.CREATED):
            try:
                await self._prepare(message_id)
            except OSError:  # the archive: nothing is wrong with the message, so try again later
                log.exception("%s: not prepared, it will be tried again", message_id)

    async def _prepare(self, message_id: UUID) -> None:
        async with self._sessions.begin() as session:
            message = await session.get_one(Message, message_id, with_for_update=True)
            if message.status != Status.CREATED:
                return
            partner = message.partner_id
            interchange = await session.get_one(Interchange, message.interchange_id)
            order = await session.get_one(Message, message.answers)
            order_file = await session.get_one(Interchange, order.interchange_id)
            header = read_header(self._archive.read(order_file.archive_path))
            assert header is not None  # an accepted order has one
            if interchange.sha256:  # an earlier version was refused, and its number is used up
                interchange.control_reference = await next_reference(session)
                interchange.source_name = _file_name(interchange.control_reference)
            try:
                made = await asyncio.to_thread(
                    compose,
                    message.document,
                    header,
                    load_outbound_mapping(self._mappings / "partners" / partner, MESSAGE_TYPE),
                    self._directory,
                    partner_rules(self._mappings, partner),
                    interchange.control_reference,
                    datetime.now(),
                )
            except (MappingError, ValueError) as error:
                log.warning("%s: %s", message.id, error)
                detail = {"error": storable(str(error))}
                if isinstance(error, MappingError):
                    detail |= {"field": error.field, "selector": error.selector}
                if isinstance(error, InvalidOutput):
                    message.issues = [issue_as_json(issue) for issue in error.issues]
                change_status(session, message, Status.FAILED, SERVICE, detail)
                return
            message.issues = [issue_as_json(issue) for issue in made.warnings]
            interchange.sha256 = hashlib.sha256(made.content).hexdigest()
            interchange.size = len(made.content)
            interchange.archive_path = await asyncio.to_thread(
                self._archive.store, partner, interchange.sha256, made.content
            )
            detail = {"file": interchange.source_name}
            change_status(session, message, Status.VALIDATED, SERVICE, detail)

    # --- 3. Send ----------------------------------------------------------------------------

    async def send(self) -> None:
        by_partner: dict[str, list[UUID]] = defaultdict(list)
        for message_id, partner in await self._waiting(Status.VALIDATED):
            by_partner[partner].append(message_id)
        await asyncio.gather(*(self._send(partner, ids) for partner, ids in by_partner.items()))

    async def _send(self, partner: str, ids: list[UUID]) -> None:
        """Trouble with one partner's account must not hold up the others."""
        try:
            async with self._open_account(partner) as files:
                for message_id in ids:
                    async with self._sessions.begin() as session:
                        # Locked during the upload: their CONTRL may come back at once.
                        message = await session.get_one(Message, message_id, with_for_update=True)
                        if message.status != Status.VALIDATED:
                            continue
                        file = await session.get_one(Interchange, message.interchange_id)
                        data = self._archive.read(file.archive_path)
                        await files.put_in_outbox(file.source_name, data)
                        change_status(session, message, Status.SENT, SERVICE)
                    log.info("%s: %s sent", partner, file.source_name)
        except Exception as error:
            log.warning("%s: can't write to the outbox, will try again: %r", partner, error)

    async def _waiting(self, status: Status) -> list[tuple[UUID, str]]:
        """Messages in this status, oldest first."""
        async with self._sessions() as session:
            rows = await session.execute(
                select(Message.id, Message.partner_id)
                .where(Message.direction == "out", Message.status == status)
                .order_by(Message.updated_at)
                .limit(self._batch)
            )
        return [(row[0], row[1]) for row in rows]


def _file_name(reference: str) -> str:
    return f"{MESSAGE_TYPE}_{reference}.edi"


def _uuid(text: str) -> UUID | None:
    try:
        return UUID(text)
    except ValueError:
        return None
