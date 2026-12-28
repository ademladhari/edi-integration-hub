"""The life of a message. Every service changes a status here, and nowhere else.

RECEIVED -> DUPLICATE                the same file came again
RECEIVED -> REJECTED                 errors, answered with a negative CONTRL
RECEIVED -> VALIDATED -> MAPPED -> DELIVERED
VALIDATED -> FAILED -> VALIDATED     a mapping error, reprocessed after the fix
RECEIVED -> FAILED -> RECEIVED       our rules for the partner are broken, so nothing was checked
MAPPED -> DEAD -> MAPPED             delivery given up, then resent by an operator
VALIDATED -> MATCHED                 a partner's CONTRL, which belongs to a message of ours

Messages that we send have a life of their own:

CREATED -> VALIDATED -> SENT -> ACKNOWLEDGED
CREATED -> FAILED -> CREATED         a mistake in our template, reprocessed after the fix
SENT -> REJECTED -> CREATED          the partner refused it, reprocessed after the fix
SENT -> VALIDATED                    sent again by an operator, because the partner lost it
"""

from collections.abc import Mapping
from enum import StrEnum
from types import MappingProxyType
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from hub_common.metrics import count_when_committed
from hub_common.models import Message, MessageEvent


class Status(StrEnum):
    RECEIVED = "RECEIVED"
    DUPLICATE = "DUPLICATE"
    REJECTED = "REJECTED"
    VALIDATED = "VALIDATED"
    FAILED = "FAILED"
    MAPPED = "MAPPED"
    DELIVERED = "DELIVERED"
    DEAD = "DEAD"
    MATCHED = "MATCHED"
    CREATED = "CREATED"
    SENT = "SENT"
    ACKNOWLEDGED = "ACKNOWLEDGED"


TRANSITIONS: Mapping[Status, frozenset[Status]] = MappingProxyType(
    {
        Status.RECEIVED: frozenset(
            {Status.DUPLICATE, Status.REJECTED, Status.VALIDATED, Status.FAILED}
        ),
        Status.VALIDATED: frozenset({Status.FAILED, Status.MAPPED, Status.MATCHED}),
        # Back to where it failed: a file that was never checked must not skip the check.
        Status.FAILED: frozenset({Status.VALIDATED, Status.RECEIVED}),
        Status.MAPPED: frozenset({Status.DELIVERED, Status.DEAD}),
        Status.DEAD: frozenset({Status.MAPPED}),
        Status.DUPLICATE: frozenset(),
        Status.REJECTED: frozenset(),
        Status.DELIVERED: frozenset(),
        Status.MATCHED: frozenset(),
    }
)
OUTBOUND_TRANSITIONS: Mapping[Status, frozenset[Status]] = MappingProxyType(
    {
        Status.CREATED: frozenset({Status.VALIDATED, Status.FAILED}),
        Status.VALIDATED: frozenset({Status.SENT}),
        Status.SENT: frozenset({Status.ACKNOWLEDGED, Status.REJECTED, Status.VALIDATED}),
        Status.FAILED: frozenset({Status.CREATED}),
        Status.REJECTED: frozenset({Status.CREATED}),
        Status.ACKNOWLEDGED: frozenset(),
    }
)


class ForbiddenTransition(Exception):
    """A service tried to change a status in a way the lifecycle doesn't allow."""

    def __init__(self, message_id: object, old: str, new: str) -> None:
        super().__init__(f"message {message_id} can't go from {old} to {new}")


def record_received(session: AsyncSession, message: Message, service: str) -> None:
    """Add a new message, with the first entry of its history."""
    _record(session, message, Status.RECEIVED, service)


def record_created(session: AsyncSession, message: Message, service: str) -> None:
    """Add a message that we are going to send."""
    message.direction = "out"
    _record(session, message, Status.CREATED, service)


def _record(session: AsyncSession, message: Message, first: Status, service: str) -> None:
    message.status = first
    session.add(message)
    session.add(MessageEvent(message_id=message.id, to_status=first, service=service))
    count_when_committed(session, message, first)


def change_status(
    session: AsyncSession,
    message: Message,
    new: Status,
    service: str,
    detail: dict[str, Any] | None = None,
) -> None:
    """Change a status and write it to the message's history, in the same transaction.

    If another service changed the message in the meantime, the commit fails with
    StaleDataError and nothing is saved: each row carries a version number.
    """
    old = Status(message.status)
    allowed = OUTBOUND_TRANSITIONS if message.direction == "out" else TRANSITIONS
    if new not in allowed.get(old, ()):
        raise ForbiddenTransition(message.id, old, new)
    message.status = new
    session.add(
        MessageEvent(
            message_id=message.id,
            from_status=old,
            to_status=new,
            service=service,
            detail=detail or {},
        )
    )
    count_when_committed(session, message, new)
