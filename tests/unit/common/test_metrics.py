"""Counting messages: only what was committed, and never under a label that a partner invents."""

from datetime import UTC, datetime, timedelta
from typing import cast

import pytest
from prometheus_client import REGISTRY
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from hub_common import metrics
from hub_common.models import Message

START = datetime(2026, 12, 26, 12, tzinfo=UTC)


def counted(partner: str, message_type: str, status: str) -> float | None:
    labels = {"partner": partner, "type": message_type, "status": status}
    return REGISTRY.get_sample_value("hub_messages_total", labels)


class Wrapped:
    """An AsyncSession is a wrapper around a normal one. The counting only needs that part."""

    def __init__(self) -> None:
        self.sync_session = Session()


def test_a_status_counts_once_it_is_committed() -> None:
    wrapped = Wrapped()
    message = Message(partner_id="commit", message_type="ORDERS")
    with wrapped.sync_session.begin():
        metrics.count_when_committed(cast(AsyncSession, wrapped), message, "MAPPED")
        assert counted("commit", "ORDERS", "MAPPED") is None
    assert counted("commit", "ORDERS", "MAPPED") == 1
    with wrapped.sync_session.begin():
        pass  # nothing new, so nothing is counted again
    assert counted("commit", "ORDERS", "MAPPED") == 1


def test_messages_from_us_are_counted_apart() -> None:
    """Otherwise a partner's refusal of our message would raise their own share of errors."""
    metrics.prepare_outbound(["apart"], ["REJECTED"])
    wrapped = Wrapped()
    message = Message(partner_id="apart", message_type="ORDRSP", direction="out")
    labels = {"partner": "apart", "status": "REJECTED"}
    assert REGISTRY.get_sample_value("hub_outbound_messages_total", labels) == 0
    with wrapped.sync_session.begin():
        metrics.count_when_committed(cast(AsyncSession, wrapped), message, "REJECTED")
    assert REGISTRY.get_sample_value("hub_outbound_messages_total", labels) == 1
    assert counted("apart", "other", "REJECTED") is None


def test_a_status_that_is_rolled_back_never_counts() -> None:
    wrapped = Wrapped()
    message = Message(partner_id="rollback", message_type="ORDERS")
    transaction = wrapped.sync_session.begin()
    metrics.count_when_committed(cast(AsyncSession, wrapped), message, "MAPPED")
    transaction.rollback()
    with wrapped.sync_session.begin():
        pass
    assert counted("rollback", "ORDERS", "MAPPED") is None


def test_partners_cannot_create_new_time_series() -> None:
    assert [metrics.type_label(t) for t in ("INVOIC", "", "PRICAT", "x" * 500)] == [
        *("INVOIC", "unknown", "other", "other")
    ]


def test_counters_start_at_zero() -> None:
    metrics.prepare(["prepared"], ["REJECTED"])
    assert counted("prepared", "ORDERS", "REJECTED") == 0
    assert counted("prepared", "unknown", "REJECTED") == 0


def journey(**seconds: float) -> dict[str, datetime]:
    return {status: START + timedelta(seconds=after) for status, after in seconds.items()}


def total(name: str, **labels: str) -> float:
    return REGISTRY.get_sample_value(name, labels) or 0


def test_a_journey_is_split_into_stages() -> None:
    names: list[tuple[str, dict[str, str]]] = [("hub_end_to_end_seconds_sum", {})] + [
        ("hub_stage_seconds_sum", {"stage": stage}) for stage in ("check", "map", "deliver")
    ]
    before = [total(name, **labels) for name, labels in names]
    metrics.observe_journey(journey(RECEIVED=0, VALIDATED=2, MAPPED=3, DELIVERED=7))
    after = [total(name, **labels) for name, labels in names]
    assert [b - a for a, b in zip(before, after, strict=True)] == pytest.approx([7, 2, 1, 4])


@pytest.mark.parametrize("rescued", ["DEAD", "FAILED"])
def test_time_that_a_person_took_is_left_out(rescued: str) -> None:
    before = total("hub_end_to_end_seconds_count")
    reached = journey(RECEIVED=0, VALIDATED=2, MAPPED=9000, DELIVERED=9001)
    metrics.observe_journey(reached | {rescued: START})
    assert total("hub_end_to_end_seconds_count") == before
