"""The life of a message. Every service changes a status here, and nowhere else.

RECEIVED -> DUPLICATE                the same file came again
RECEIVED -> REJECTED                 errors, answered with a negative CONTRL
RECEIVED -> VALIDATED -> MAPPED -> DELIVERED
VALIDATED -> FAILED -> VALIDATED     a mapping error, reprocessed after the fix
RECEIVED -> FAILED -> RECEIVED       our rules for the partner are broken, so nothing was checked
MAPPED -> DEAD -> MAPPED             delivery given up, then resent by an operator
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


TRANSITIONS: Mapping[Status, frozenset[Status]] = MappingProxyType(
    {
        Status.RECEIVED: frozenset(
            {Status.DUPLICATE, Status.REJECTED, Status.VALIDATED, Status.FAILED}
        ),
        Status.VALIDATED: frozenset({Status.FAILED, Status.MAPPED}),
        # Back to where it failed: a file that was never checked must not skip the check.
        Status.FAILED: frozenset({Status.VALIDATED, Status.RECEIVED}),
        Status.MAPPED: frozenset({Status.DELIVERED, Status.DEAD}),
        Status.DEAD: frozenset({Status.MAPPED}),
        Status.DUPLICATE: frozenset(),
        Status.REJECTED: frozenset(),
        Status.DELIVERED: frozenset(),
    }
)


class ForbiddenTransition(Exception):
    """A service tried to change a status in a way the lifecycle doesn't allow."""

    def __init__(self, message_id: object, old: str, new: str) -> None:
        super().__init__(f"message {message_id} can't go from {old} to {new}")


def record_received(session: AsyncSession, message: Message, service: str) -> None:
    """Add a new message, with the first entry of its history."""
    message.status = Status.RECEIVED
    session.add(message)
    session.add(MessageEvent(message_id=message.id, to_status=Status.RECEIVED, service=service))
    count_when_committed(session, message, Status.RECEIVED)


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
    if new not in TRANSITIONS[old]:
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
