"""Hands mapped messages to the ERP, exactly once from the ERP's point of view.

The network can fail after the ERP has stored a document but before we hear about it. So we may
have to send it again, and every try carries the message's id as its idempotency key: the ERP
stores one document per key.

What happens after a try:

    the ERP took it                   DELIVERED
    no answer, 5xx, 429 or 408        RabbitMQ hands it out again later, a limited number of times
    any other 4xx, a "no" for good    edi.dead at once, because asking again won't change it

Everything that ends up in edi.dead is marked DEAD here, in one place, whatever the reason was.
"""

import logging
import time
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

import httpx
from aio_pika.abc import AbstractIncomingMessage
from prometheus_client import Counter, Histogram
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from hub_common import metrics, queues
from hub_common.db import Sessions
from hub_common.lifecycle import Status, change_status
from hub_common.models import DeliveryAttempt, Interchange, Message, MessageEvent

SERVICE = "delivery"
ATTEMPTS = Counter(
    "hub_delivery_attempts_total", "Tries to hand a message to the ERP", ["partner", "result"]
)
DURATION = Histogram("hub_delivery_seconds", "How long the ERP took to answer")

WORTH_REPEATING = {408, 425, 429}
MAX_ERROR = 500  # characters

log = logging.getLogger(__name__)


class Result(StrEnum):
    DELIVERED = "delivered"
    FAILED = "failed"
    REFUSED = "refused"


@dataclass(frozen=True, slots=True)
class Answer:
    result: Result
    status_code: int | None
    error: str | None
    duration_ms: int


class Delivery:
    def __init__(self, sessions: Sessions, erp: httpx.AsyncClient) -> None:
        self._sessions = sessions
        self._erp = erp

    async def deliver(self, queued: AbstractIncomingMessage) -> None:
        """Handle one message from edi.mapped."""
        message = await self._waiting(queues.DeliveryEntry.read(queued))
        if message is None:
            await queued.ack()  # an extra copy: it was delivered or given up already
            return
        answer = await self._ask(message)
        await self._save(message, answer)
        ATTEMPTS.labels(message.partner_id, answer.result).inc()
        match answer.result:
            case Result.DELIVERED:
                await queued.ack()
            case Result.FAILED:
                tries = queues.failed_tries(queued) + 1
                log.warning("%s: try %d failed: %s", message.id, tries, answer.error)
                await queued.reject(requeue=True)
            case Result.REFUSED:
                log.warning("%s: refused by the ERP: %s", message.id, answer.error)
                await queued.reject(requeue=False)

    async def _waiting(self, entry: queues.DeliveryEntry) -> Message | None:
        """The message, if it still has to be delivered.

        Taking the lock waits for a resend that is just being saved (see hub_api.actions).
        """
        async with self._sessions() as session:
            message = await session.get(Message, entry.message_id, with_for_update=True)
        return message if message and message.status == Status.MAPPED else None

    async def _ask(self, message: Message) -> Answer:
        start = time.monotonic()
        status_code, error = None, None
        try:
            response = await self._erp.post(
                "/documents", json=message.document, headers={"Idempotency-Key": str(message.id)}
            )
        except httpx.HTTPError as problem:
            error = f"{type(problem).__name__}: {problem}"
            result = Result.FAILED
        else:
            status_code = response.status_code
            if response.is_success:
                result = Result.DELIVERED
            else:
                error = response.text
                final = response.is_client_error and status_code not in WORTH_REPEATING
                result = Result.REFUSED if final else Result.FAILED
        duration = time.monotonic() - start
        DURATION.observe(duration)
        return Answer(
            result, status_code, error[:MAX_ERROR] if error else None, round(duration * 1000)
        )

    async def _save(self, message: Message, answer: Answer) -> None:
        journey: dict[str, datetime] = {}
        async with self._sessions.begin() as session:
            session.add(
                DeliveryAttempt(
                    message_id=message.id,
                    duration_ms=answer.duration_ms,
                    status_code=answer.status_code,
                    error=answer.error,
                )
            )
            if answer.result is not Result.DELIVERED:
                return
            row = await session.get_one(Message, message.id, with_for_update=True)
            if row.status == Status.MAPPED:  # another copy may have been faster
                change_status(session, row, Status.DELIVERED, SERVICE)
                await session.flush()
                journey = await _journey(session, row)
        if journey:
            metrics.observe_journey(journey)
            log.info("%s: %s %s delivered", row.id, row.message_type, row.document_number)

    async def record_dead(self, queued: AbstractIncomingMessage) -> None:
        """Handle one message from edi.dead: mark it DEAD, so an operator sees it."""
        entry = queues.DeliveryEntry.read(queued)
        async with self._sessions.begin() as session:
            message = await session.get(Message, entry.message_id, with_for_update=True)
            current = message is not None and message.version == entry.version
            if message is not None and current and message.status == Status.MAPPED:
                last = await session.scalar(
                    select(DeliveryAttempt)
                    .where(DeliveryAttempt.message_id == message.id)
                    .order_by(DeliveryAttempt.id.desc())
                    .limit(1)
                )
                detail = {
                    "reason": str(queued.headers.get("x-first-death-reason", "")),
                    "status_code": last.status_code if last else None,
                    "error": last.error if last else None,
                }
                change_status(session, message, Status.DEAD, SERVICE, detail)
                log.error("%s: given up: %s", message.id, detail)
        await queued.ack()


async def _journey(session: AsyncSession, message: Message) -> dict[str, datetime]:
    """When the message reached each status. It was received when its file was."""
    events = await session.execute(
        select(MessageEvent.to_status, MessageEvent.at)
        .where(MessageEvent.message_id == message.id)
        .order_by(MessageEvent.id)
    )
    file = await session.get_one(Interchange, message.interchange_id)
    return {row[0]: row[1] for row in events} | {Status.RECEIVED: file.received_at}
