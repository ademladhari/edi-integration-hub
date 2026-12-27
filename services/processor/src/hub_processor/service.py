"""Checks received files, answers the partner, and turns accepted messages into JSON.

The work on one file has four parts, and each looks at the database to see if it is still to do:

    1. check      RECEIVED -> VALIDATED or REJECTED, and write the CONTRL answer to the database.
                  If our own rules for the partner can't be read: RECEIVED -> FAILED, no answer yet
    2. map        VALIDATED -> MAPPED or FAILED
                  A partner's CONTRL isn't mapped. It says whether they took a message of ours, so
                  that one becomes ACKNOWLEDGED or REJECTED, and the CONTRL itself MATCHED
    3. queue      tell the delivery service about every MAPPED message
    4. answer     put the CONTRL file in the partner's outbox

So the same file can be handed to the processor any number of times: after a crash, it carries on
where it stopped, and a finished file changes nothing. The answer comes last, because a partner's
unreachable SFTP account must not hold up their orders.
"""

import asyncio
import logging
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

from aio_pika.abc import AbstractChannel
from prometheus_client import Histogram
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from edi_core import Directory, Issue, RuleSettings, Verdict, parse, read_verdict
from edi_mapping import MappingError, PartnerMapping, load_mapping
from hub_common import queues
from hub_common.archive import Archive
from hub_common.checking import issue_as_json, next_reference, partner_rules
from hub_common.db import Sessions
from hub_common.lifecycle import Status, change_status, record_received
from hub_common.models import Acknowledgement, Interchange, Message
from hub_common.sftp import OpenAccount
from hub_common.text import storable
from hub_processor import analysis
from hub_processor.orders import open_quantities

SERVICE = "processor"
DURATION = Histogram("hub_processing_seconds", "Time to process one file")

log = logging.getLogger(__name__)


class Processor:
    def __init__(
        self,
        sessions: Sessions,
        channel: AbstractChannel,
        archive: Archive,
        open_account: OpenAccount,
        directory: Directory,
        mappings: Path,
    ) -> None:
        self._sessions = sessions
        self._channel = channel
        self._archive = archive
        self._open_account = open_account
        self._directory = directory
        self._mappings = mappings

    async def process(self, interchange_id: UUID) -> None:
        """Do whatever is still to do for a file. An exception means: try again later."""
        with DURATION.time():
            await self._check(interchange_id)
            await self._map(interchange_id)
            await self._queue(interchange_id)
            await self._send_answer(interchange_id)

    # --- 1. Check ---------------------------------------------------------------------------

    async def _check(self, interchange_id: UUID) -> None:
        async with self._sessions.begin() as session:
            interchange, messages = await _load(session, interchange_id)
            if messages[0].status != Status.RECEIVED:
                return
            partner = interchange.partner_id
            data = self._archive.read(interchange.archive_path)
            # Parsing uses the processor, not the network, so it runs beside the event loop.
            file = await asyncio.to_thread(analysis.read_file, data, self._directory)
            try:
                rules = partner_rules(self._mappings, partner)
            except ValueError as error:
                self._give_up_checking(session, messages[0], file, f"{partner} rules.yaml: {error}")
            else:
                await self._judge(session, interchange, messages, file, rules)

    def _give_up_checking(
        self, session: AsyncSession, message: Message, file: analysis.ReadFile, problem: str
    ) -> None:
        """Without the partner's rules we can neither accept nor reject. So an operator has to
        correct them first, and the partner gets no answer until then."""
        log.error("%s: not checked: %s", message.id, problem)
        if first := analysis.first_message(file, self._directory):
            # Not the order number: nobody may rely on an order that wasn't checked.
            message.message_type = storable(first.message_type)
            message.reference = storable(first.reference)
            message.document_number = storable(first.document_number)
        change_status(session, message, Status.FAILED, SERVICE, {"error": storable(problem)})

    async def _judge(
        self,
        session: AsyncSession,
        interchange: Interchange,
        messages: list[Message],
        file: analysis.ReadFile,
        rules: RuleSettings,
    ) -> None:
        """Decide about every message of a file. Adds those after the first to `messages`."""
        partner = interchange.partner_id
        ordered = await open_quantities(
            session,
            self._archive,
            self._directory,
            partner,
            analysis.despatched_orders(file, self._directory),
            interchange.id,
        )
        now = datetime.now()
        findings, issues = await asyncio.to_thread(
            analysis.judge, file, self._directory, rules, now, ordered
        )
        for index, finding in enumerate(findings):
            verdict = analysis.verdict_of(finding, self._directory)
            if verdict and await _sent_message(session, partner, verdict.reference) is None:
                findings[index] = analysis.refuse_unknown_reference(finding, verdict)
        for position, finding in enumerate(findings, 1):
            if position > 1:
                message = Message(
                    id=uuid4(), interchange_id=interchange.id, position=position,
                    partner_id=partner,
                )  # fmt: skip
                record_received(session, message, SERVICE)
                messages.append(message)
            message = messages[position - 1]
            message.message_type = storable(finding.message_type)
            message.reference = storable(finding.reference)
            message.document_number = storable(finding.document_number)
            message.order_number = storable(finding.order_number)
            message.despatched_orders = [storable(one) for one in finding.despatched_orders]
            message.issues = [issue_as_json(issue) for issue in finding.issues]
        await session.flush()  # the messages must exist before their history
        await _describe_copies(session, messages[0])
        for message, finding in zip(messages, findings, strict=True):
            status = Status.VALIDATED if finding.accepted else Status.REJECTED
            detail = {"errors": len(finding.issues)} if not finding.accepted else None
            change_status(session, message, status, SERVICE, detail)
        await self._write_answer(session, interchange, file, issues, now)

    async def _write_answer(
        self,
        session: AsyncSession,
        interchange: Interchange,
        file: analysis.ReadFile,
        issues: tuple[Issue, ...],
        now: datetime,
    ) -> None:
        reference = await next_reference(session)
        answer = await asyncio.to_thread(
            analysis.answer, file, issues, self._directory, reference, now
        )
        if answer is None:
            return
        if isinstance(answer, str):
            log.warning("%s: no CONTRL for %s: %s", interchange.partner_id, interchange.id, answer)
            return
        session.add(
            Acknowledgement(
                interchange_id=interchange.id,
                control_reference=reference,
                accepted=answer.accepted,
                file_name=f"CONTRL_{reference}.edi",
                content=answer.content,
            )
        )

    # --- 2. Map -----------------------------------------------------------------------------

    async def _map(self, interchange_id: UUID) -> None:
        async with self._sessions.begin() as session:
            interchange, messages = await _load(session, interchange_id)
            waiting = [m for m in messages if m.status == Status.VALIDATED]
            if not waiting:
                return
            partner = interchange.partner_id
            data = self._archive.read(interchange.archive_path)
            file = await asyncio.to_thread(parse, data)
            # Read again for every file, so a corrected mapping works at once.
            mappings: dict[str, PartnerMapping | MappingError] = {}
            for message in waiting:
                kind = message.message_type
                if kind == "CONTRL":
                    contrl = file.messages[message.position - 1]
                    await self._match(session, message, read_verdict(contrl, self._directory))
                    continue
                if kind not in mappings:
                    mappings[kind] = self._mapping(partner, kind)
                try:
                    mapping = mappings[kind]
                    if isinstance(mapping, MappingError):
                        raise mapping
                    document = await asyncio.to_thread(
                        mapping.apply, file.messages[message.position - 1], self._directory
                    )
                except MappingError as error:
                    log.warning("%s: %s", message.id, error)
                    detail = {
                        "error": storable(str(error)),
                        "field": error.field,
                        "selector": error.selector,
                    }
                    change_status(session, message, Status.FAILED, SERVICE, detail)
                else:
                    message.document = document.model_dump(mode="json", exclude_none=True)
                    change_status(session, message, Status.MAPPED, SERVICE)

    def _mapping(self, partner: str, message_type: str) -> PartnerMapping | MappingError:
        try:
            return load_mapping(self._mappings / "partners" / partner, message_type)
        except MappingError as error:
            return error

    async def _match(self, session: AsyncSession, message: Message, verdict: Verdict) -> None:
        """Record what a partner says about a message of ours."""
        ours = await _sent_message(session, message.partner_id, verdict.reference, lock=True)
        if ours is None:  # it was there during the check, so somebody has just sent a new version
            detail = {"error": f"the file {verdict.reference} has been replaced by a newer one"}
            change_status(session, message, Status.FAILED, SERVICE, detail)
            return
        if ours.status == Status.VALIDATED:
            # The outbound service uploaded it, and stopped before it could write that down.
            change_status(session, ours, Status.SENT, SERVICE, {"known from": "their CONTRL"})
        if ours.status == Status.SENT:
            if verdict.accepted:
                change_status(session, ours, Status.ACKNOWLEDGED, SERVICE)
            else:
                reasons = [storable(reason) for reason in verdict.reasons]
                change_status(session, ours, Status.REJECTED, SERVICE, {"reasons": reasons})
                log.error("%s refused %s: %s", ours.partner_id, verdict.reference, reasons)
        message.answers = ours.id
        message.document_number, message.order_number = verdict.reference, ours.order_number
        change_status(session, message, Status.MATCHED, SERVICE, {"accepted": verdict.accepted})

    # --- 3. Queue ---------------------------------------------------------------------------

    async def _queue(self, interchange_id: UUID) -> None:
        """May repeat messages that are already queued. The delivery service recognises them."""
        async with self._sessions() as session:
            mapped = await session.execute(
                select(Message.id, Message.version)
                .where(Message.interchange_id == interchange_id, Message.status == Status.MAPPED)
                .order_by(Message.position)
            )
        entries = [queues.DeliveryEntry(message_id, version) for message_id, version in mapped]
        await asyncio.gather(
            *(queues.publish(self._channel, queues.MAPPED, entry) for entry in entries)
        )

    # --- 4. Answer --------------------------------------------------------------------------

    async def _send_answer(self, interchange_id: UUID) -> None:
        async with self._sessions.begin() as session:
            answer = await session.scalar(
                select(Acknowledgement)
                .where(Acknowledgement.interchange_id == interchange_id)
                .with_for_update()
            )
            if answer is None or answer.sent_at is not None:
                return
            interchange = await session.get_one(Interchange, interchange_id)
            async with self._open_account(interchange.partner_id) as files:
                await files.put_in_outbox(answer.file_name, answer.content)
            answer.sent_at = datetime.now(UTC)
        verdict = "accepted" if answer.accepted else "rejected"
        log.info("%s: %s sent (%s)", interchange.partner_id, answer.file_name, verdict)


async def _describe_copies(session: AsyncSession, first: Message) -> None:
    """Copies that arrived before we knew what the original is."""
    copies = select(Interchange.id).where(Interchange.duplicate_of == first.interchange_id)
    await session.execute(
        update(Message)
        .where(Message.interchange_id.in_(copies))
        .values(
            message_type=first.message_type,
            reference=first.reference,
            document_number=first.document_number,
            order_number=first.order_number,
        )
    )


async def _sent_message(
    session: AsyncSession, partner: str, reference: str, lock: bool = False
) -> Message | None:
    """The message of ours in the file with this control reference, if there is such a file."""
    query = (
        select(Message)
        .join(Interchange)
        .where(
            Interchange.partner_id == partner,
            Interchange.direction == "out",
            Interchange.control_reference == reference,
            Interchange.sha256 != "",
            Interchange.duplicate_of.is_(None),  # always so, but then the index can be used
        )
    )
    if lock:
        query = query.with_for_update(of=Message).execution_options(populate_existing=True)
    return await session.scalar(query)


async def _load(session: AsyncSession, interchange_id: UUID) -> tuple[Interchange, list[Message]]:
    """A file and its messages. Locked, so two processors can't work on the same file at once."""
    interchange = await session.get_one(Interchange, interchange_id, with_for_update=True)
    messages = await session.scalars(
        select(Message).where(Message.interchange_id == interchange_id).order_by(Message.position)
    )
    return interchange, list(messages)
