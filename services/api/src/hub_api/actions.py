"""What an operator can do: send a dead message again, or process a failed one again.

The order matters: lock the row, change it, queue it, and only then commit. If the queue doesn't
take it, nothing is changed. If the commit fails, the queue entry finds an unchanged message and
does nothing. The receiving service takes the same lock first, so it can't look too early.

Messages that we send need no queue: the outbound service looks for them by their status.
"""

from uuid import UUID

from aio_pika.abc import AbstractChannel
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from hub_common import queues
from hub_common.db import Sessions
from hub_common.lifecycle import Status, change_status
from hub_common.models import Interchange, Message, MessageEvent

SERVICE = "api"
MAX_AT_ONCE = 1000


class Selection(BaseModel):
    ids: list[UUID] = Field(min_length=1, max_length=MAX_AT_ONCE)


class Skipped(BaseModel):
    id: UUID
    reason: str


class Outcome(BaseModel):
    done: list[UUID] = []
    skipped: list[Skipped] = []


# Which messages of ours an action applies to, and what they become.
OUTBOUND: dict[Status, tuple[tuple[Status, ...], Status]] = {
    Status.MAPPED: ((Status.SENT,), Status.VALIDATED),
    Status.VALIDATED: ((Status.FAILED, Status.REJECTED), Status.CREATED),
}


class Actions:
    def __init__(self, sessions: Sessions, channel: AbstractChannel) -> None:
        self._sessions = sessions
        self._channel = channel

    async def resend(self, ids: list[UUID], user: str) -> Outcome:
        """DEAD -> MAPPED: deliver again, with a full set of tries.
        For a message of ours, SENT -> VALIDATED: the same file goes to the outbox again."""
        return await self._each(ids, Status.DEAD, Status.MAPPED, user)

    async def reprocess(self, ids: list[UUID], user: str) -> Outcome:
        """FAILED -> VALIDATED: map again, with the mapping as it is now. If the message failed
        before it was checked: FAILED -> RECEIVED, so that it is checked first.
        For a message of ours, FAILED or REJECTED -> CREATED: a new file is made."""
        return await self._each(ids, Status.FAILED, Status.VALIDATED, user)

    async def _each(self, ids: list[UUID], old: Status, new: Status, user: str) -> Outcome:
        """Each message on its own, so one that can't be changed doesn't stop the others."""
        outcome = Outcome()
        for message_id in dict.fromkeys(ids):
            if reason := await self._change(message_id, old, new, user):
                outcome.skipped.append(Skipped(id=message_id, reason=reason))
            else:
                outcome.done.append(message_id)
        return outcome

    async def _change(self, message_id: UUID, old: Status, new: Status, user: str) -> str | None:
        async with self._sessions.begin() as session:
            found = await session.get(Message, message_id)
            if found is None:
                return "there is no such message"
            # First the file, then the message: the same sequence as in the processor.
            if new is Status.VALIDATED:
                await session.get_one(Interchange, found.interchange_id, with_for_update=True)
            message = await session.get_one(
                Message, message_id, with_for_update=True, populate_existing=True
            )
            if message.direction == "out":
                possible, new = OUTBOUND[new]
                if message.status not in possible:
                    return f"it is {message.status}, not {' or '.join(possible)}"
                change_status(session, message, new, SERVICE, {"by": user})
                return None
            if message.status != old:
                return f"it is {message.status}, not {old}"
            if new is Status.VALIDATED and await _was_never_checked(session, message_id):
                new = Status.RECEIVED
            change_status(session, message, new, SERVICE, {"by": user})
            await session.flush()
            if new is Status.MAPPED:
                entry = queues.DeliveryEntry(message.id, message.version)
                await queues.publish(self._channel, queues.MAPPED, entry)
            else:
                file = queues.FileEntry(message.interchange_id)
                await queues.publish(self._channel, queues.RECEIVED, file)
        return None


async def _was_never_checked(session: AsyncSession, message_id: UUID) -> bool:
    """Whether a FAILED message failed right after it came in."""
    before = await session.scalar(
        select(MessageEvent.from_status)
        .where(MessageEvent.message_id == message_id, MessageEvent.to_status == Status.FAILED)
        .order_by(MessageEvent.id.desc())
        .limit(1)
    )
    return before == Status.RECEIVED
