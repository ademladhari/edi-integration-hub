"""What the hub counts and measures about messages, for Prometheus.

Statuses are counted in one place, right where they change (see hub_common.lifecycle), so no
service can forget one. A change only counts once it is committed.
"""

from collections.abc import Iterable, Mapping
from datetime import datetime

from prometheus_client import Counter, Histogram
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from hub_common.models import Message

KNOWN_TYPES = ("ORDERS", "DESADV", "INVOIC", "CONTRL")

MESSAGES = Counter(
    "hub_messages_total",
    "Messages from partners that reached a status. The type is unknown until the file is checked",
    ["partner", "type", "status"],
)
OUTBOUND = Counter(
    "hub_outbound_messages_total",
    "Messages from us to partners that reached a status",
    ["partner", "status"],
)
STAGE = Histogram(
    "hub_stage_seconds",
    "Time a delivered message spent in each stage, with the wait in the queue before it",
    ["stage"],
    buckets=(0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60, 120, 300),
)
END_TO_END = Histogram(
    "hub_end_to_end_seconds",
    "Time from RECEIVED to DELIVERED, of messages that didn't wait for an operator",
    buckets=(0.1, 0.25, 0.5, 1, 1.5, 2, 3, 5, 7.5, 10, 15, 30, 60, 120, 300),
)

STAGES = {
    "check": ("RECEIVED", "VALIDATED"),
    "map": ("VALIDATED", "MAPPED"),
    "deliver": ("MAPPED", "DELIVERED"),
}

_PENDING = "hub_statuses_to_count"


def type_label(message_type: str) -> str:
    """The type comes out of partners' files. Without this, every odd one would become a time
    series of its own, and Prometheus keeps each of them in memory."""
    if not message_type:
        return "unknown"
    return message_type if message_type in KNOWN_TYPES else "other"


def prepare(partners: Iterable[str], statuses: Iterable[str]) -> None:
    """Start counters at 0. Prometheus can't see an increase if the first value it reads is 5."""
    statuses = tuple(statuses)
    for partner in partners:
        for message_type in (*KNOWN_TYPES, "unknown", "other"):
            for status in statuses:
                MESSAGES.labels(partner, message_type, status)


def prepare_outbound(partners: Iterable[str], statuses: Iterable[str]) -> None:
    statuses = tuple(statuses)
    for partner in partners:
        for status in statuses:
            OUTBOUND.labels(partner, status)


def count_when_committed(session: AsyncSession, message: Message, status: str) -> None:
    session.sync_session.info.setdefault(_PENDING, []).append((message, status))


@event.listens_for(Session, "after_commit")
def _count(session: Session) -> None:
    for message, status in session.info.pop(_PENDING, ()):
        # From the plain values: this is no moment to load something from the database.
        if message.__dict__.get("direction") == "out":
            OUTBOUND.labels(message.partner_id, status).inc()
            continue
        message_type = message.__dict__.get("message_type") or ""
        MESSAGES.labels(message.partner_id, type_label(message_type), status).inc()


@event.listens_for(Session, "after_rollback")
def _forget(session: Session) -> None:
    session.info.pop(_PENDING, None)


def observe_journey(reached: Mapping[str, datetime]) -> None:
    """Record how long a delivered message took, from the times at which it got each status.

    Messages that an operator had to rescue are left out. Their time says how long people took,
    and one resend after an outage would hide how fast the hub is.
    """
    if "FAILED" in reached or "DEAD" in reached:
        return
    END_TO_END.observe((reached["DELIVERED"] - reached["RECEIVED"]).total_seconds())
    for stage, (start, end) in STAGES.items():
        STAGE.labels(stage).observe((reached[end] - reached[start]).total_seconds())
