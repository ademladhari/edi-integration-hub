"""What the API reads from the database."""

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from sqlalchemy import ColumnElement, and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from hub_common.lifecycle import Status
from hub_common.models import (
    Acknowledgement,
    DeliveryAttempt,
    Interchange,
    Message,
    MessageEvent,
    Partner,
)


class FromRow(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class MessageSummary(FromRow):
    id: UUID
    partner_id: str
    direction: Literal["in", "out"]
    """in: from the partner. out: from us."""
    message_type: str
    document_number: str
    order_number: str
    status: Status
    created_at: datetime
    updated_at: datetime


class Page(BaseModel):
    items: list[MessageSummary]
    total: int


class Event(FromRow):
    at: datetime
    from_status: Status | None
    to_status: Status
    service: str
    detail: dict[str, Any]


class Attempt(FromRow):
    at: datetime
    duration_ms: int
    status_code: int | None
    error: str | None


class File(FromRow):
    id: UUID
    source_name: str
    control_reference: str
    size: int
    sha256: str
    received_at: datetime


class Answer(BaseModel):
    accepted: bool
    file_name: str
    content: str
    created_at: datetime
    sent_at: datetime | None


class Related(FromRow):
    id: UUID
    message_type: str
    document_number: str
    status: Status


class MessageDetail(MessageSummary):
    reference: str
    position: int
    issues: list[dict[str, Any]]
    document: dict[str, Any] | None
    file: File
    events: list[Event]
    attempts: list[Attempt]
    acknowledgement: Answer | None
    duplicate_of: UUID | None
    """For a duplicate, the message in the original file."""
    related: list[Related]
    """What it answers and what answers it: an order, our response, the partner's CONTRL."""


class PartnerHealth(BaseModel):
    id: str
    name: str
    active: bool
    last_message_at: datetime | None
    messages: int
    """Since the given time."""
    rejected: int
    open_failed: int
    """Waiting for a corrected mapping, from any time."""
    open_dead: int
    unconfirmed: int
    """Messages from us that they haven't confirmed yet, or have refused."""


def _contains(text: str) -> str:
    """A LIKE pattern that takes % and _ literally."""
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def conditions(
    partner: str | None,
    message_type: str | None,
    statuses: list[Status] | None,
    since: datetime | None,
    until: datetime | None,
    number: str | None,
    direction: str | None = None,
) -> list[ColumnElement[bool]]:
    found: list[ColumnElement[bool]] = []
    if partner:
        found.append(Message.partner_id == partner)
    if direction:
        found.append(Message.direction == direction)
    if message_type:
        found.append(Message.message_type == message_type.upper())
    if statuses:
        found.append(Message.status.in_(statuses))
    if since:
        found.append(Message.created_at >= since)
    if until:
        found.append(Message.created_at < until)
    if number:
        pattern = _contains(number.strip())
        found.append(
            or_(Message.document_number.ilike(pattern), Message.order_number.ilike(pattern))
        )
    return found


async def search(
    session: AsyncSession, where: list[ColumnElement[bool]], limit: int, offset: int
) -> Page:
    """The newest messages first."""
    rows = await session.scalars(
        select(Message)
        .where(*where)
        .order_by(Message.created_at.desc(), Message.position, Message.id)
        .limit(limit)
        .offset(offset)
    )
    total = await session.scalar(select(func.count()).select_from(Message).where(*where))
    return Page(items=[MessageSummary.model_validate(row) for row in rows], total=total or 0)


async def detail(session: AsyncSession, message_id: UUID) -> MessageDetail | None:
    message = await session.get(Message, message_id)
    if message is None:
        return None
    interchange = await session.get_one(Interchange, message.interchange_id)
    events = await session.scalars(
        select(MessageEvent).where(MessageEvent.message_id == message_id).order_by(MessageEvent.id)
    )
    attempts = await session.scalars(
        select(DeliveryAttempt)
        .where(DeliveryAttempt.message_id == message_id)
        .order_by(DeliveryAttempt.id)
    )
    answer = await session.scalar(
        select(Acknowledgement).where(Acknowledgement.interchange_id == interchange.id)
    )
    original = None
    if interchange.duplicate_of:
        original = await session.scalar(
            select(Message.id).where(
                Message.interchange_id == interchange.duplicate_of,
                Message.position == message.position,
            )
        )
    related = await session.scalars(
        select(Message)
        .where(or_(Message.id == message.answers, Message.answers == message_id))
        .order_by(Message.created_at)
    )
    return MessageDetail(
        **MessageSummary.model_validate(message).model_dump(),
        reference=message.reference,
        position=message.position,
        issues=message.issues,
        document=message.document,
        file=File.model_validate(interchange),
        events=[Event.model_validate(event) for event in events],
        attempts=[Attempt.model_validate(attempt) for attempt in attempts],
        acknowledgement=Answer(
            accepted=answer.accepted,
            file_name=answer.file_name,
            content=answer.content.decode("latin-1"),
            created_at=answer.created_at,
            sent_at=answer.sent_at,
        )
        if answer
        else None,
        duplicate_of=original,
        related=[Related.model_validate(row) for row in related],
    )


async def partner_health(session: AsyncSession, since: datetime) -> list[PartnerHealth]:
    incoming = Message.direction == "in"
    recent = and_(incoming, Message.created_at >= since)
    unconfirmed = and_(~incoming, Message.status.in_((Status.SENT, Status.REJECTED)))
    rows = await session.execute(
        select(
            Partner,
            func.max(Message.created_at).filter(incoming),
            func.count(Message.id).filter(recent),
            func.count(Message.id).filter(and_(recent, Message.status == Status.REJECTED)),
            func.count(Message.id).filter(Message.status == Status.FAILED),
            func.count(Message.id).filter(Message.status == Status.DEAD),
            func.count(Message.id).filter(unconfirmed),
        )
        .outerjoin(Message, Message.partner_id == Partner.id)
        .group_by(Partner.id)
        .order_by(Partner.id)
    )
    return [
        PartnerHealth(
            id=partner.id,
            name=partner.name,
            active=partner.active,
            last_message_at=last,
            messages=messages,
            rejected=rejected,
            open_failed=failed,
            open_dead=dead,
            unconfirmed=waiting,
        )
        for partner, last, messages, rejected, failed, dead, waiting in rows
    ]


async def open_messages(session: AsyncSession) -> dict[tuple[str, str], int]:
    """How many messages of each partner are in each status that isn't an end. For the metrics."""
    waiting = (
        *(Status.RECEIVED, Status.VALIDATED, Status.FAILED, Status.MAPPED, Status.DEAD),
        *(Status.CREATED, Status.SENT),
    )
    partners = await session.scalars(select(Partner.id))
    rows = await session.execute(
        select(Message.partner_id, Message.status, func.count())
        .where(Message.status.in_(waiting))
        .group_by(Message.partner_id, Message.status)
    )
    found = {(partner, str(status)): 0 for partner in partners for status in waiting}
    return found | {(partner, status): count for partner, status, count in rows}


async def last_messages(session: AsyncSession) -> dict[str, datetime]:
    """When each partner last sent something. If never: when we got to know them.

    Written with "between" and two sort keys, so that only the index on partner, direction and
    time fits. For `max(created_at)`, PostgreSQL may walk through the messages of all partners,
    newest first, until it meets one of this partner. If they are quiet, that is the whole table:
    54 seconds in the load test.
    """
    last = (
        select(Message.created_at)
        .where(Message.partner_id == Partner.id, Message.direction.between("in", "in"))
        .order_by(Message.direction.desc(), Message.created_at.desc())
        .limit(1)
        .correlate(Partner)
        .scalar_subquery()
    )
    rows = await session.execute(select(Partner.id, func.coalesce(last, Partner.created_at)))
    return {row[0]: row[1] for row in rows}


async def oldest_unconfirmed(session: AsyncSession) -> dict[str, datetime]:
    """Since when each partner's oldest message from us has made no progress, wherever it is on
    its way to being confirmed. Partners without such a message are left out."""
    under_way = (Status.CREATED, Status.VALIDATED, Status.SENT)
    rows = await session.execute(
        select(Message.partner_id, func.min(Message.updated_at))
        .where(Message.direction == "out", Message.status.in_(under_way))
        .group_by(Message.partner_id)
    )
    return {row[0]: row[1] for row in rows}


async def refused_by_partners(session: AsyncSession) -> dict[str, int]:
    """How many messages of ours each partner has refused, and nobody has corrected yet."""
    refused = and_(Message.direction == "out", Message.status == Status.REJECTED)
    rows = await session.execute(
        select(Partner.id, func.count(Message.id))
        .outerjoin(Message, and_(Message.partner_id == Partner.id, refused))
        .group_by(Partner.id)
    )
    return {row[0]: row[1] for row in rows}
