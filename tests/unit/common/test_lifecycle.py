"""Every pair of statuses: the drawn arrows are allowed, all others are refused."""

from itertools import product
from typing import cast
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from hub_common.lifecycle import (
    OUTBOUND_TRANSITIONS,
    TRANSITIONS,
    ForbiddenTransition,
    Status,
    change_status,
    record_created,
    record_received,
)
from hub_common.models import STATUSES, Message, MessageEvent

# The arrows of the diagram in PLAN.md, typed again by hand. The last two came later: see "A file
# that we can't check" in docs/decisions.md.
DRAWN = {
    ("RECEIVED", "DUPLICATE"),
    ("RECEIVED", "REJECTED"),
    ("RECEIVED", "VALIDATED"),
    ("VALIDATED", "FAILED"),
    ("FAILED", "VALIDATED"),
    ("VALIDATED", "MAPPED"),
    ("MAPPED", "DEAD"),
    ("DEAD", "MAPPED"),
    ("MAPPED", "DELIVERED"),
    ("RECEIVED", "FAILED"),
    ("FAILED", "RECEIVED"),
    ("VALIDATED", "MATCHED"),
}
# Messages from us: see step 19 in docs/decisions.md.
DRAWN_OUTBOUND = {
    ("CREATED", "VALIDATED"),
    ("CREATED", "FAILED"),
    ("FAILED", "CREATED"),
    ("VALIDATED", "SENT"),
    ("SENT", "ACKNOWLEDGED"),
    ("SENT", "REJECTED"),
    ("SENT", "VALIDATED"),
    ("REJECTED", "CREATED"),
}


class FakeSession:
    """Collects what would be saved."""

    def __init__(self) -> None:
        self.added: list[object] = []
        self.sync_session = Session()

    def add(self, item: object) -> None:
        self.added.append(item)


def session() -> tuple[AsyncSession, list[object]]:
    fake = FakeSession()
    return cast(AsyncSession, fake), fake.added


@pytest.mark.parametrize("direction", ["in", "out"])
@pytest.mark.parametrize(("old", "new"), [*product(Status, Status)])
def test_only_the_drawn_arrows_are_allowed(old: Status, new: Status, direction: str) -> None:
    db, added = session()
    message = Message(id=uuid4(), status=old, direction=direction)
    if (old, new) in (DRAWN if direction == "in" else DRAWN_OUTBOUND):
        change_status(db, message, new, "test", {"why": "because"})
        assert message.status == new
        (event,) = added
        assert isinstance(event, MessageEvent)
        assert (event.message_id, event.from_status, event.to_status) == (message.id, old, new)
        assert (event.service, event.detail) == ("test", {"why": "because"})
    else:
        with pytest.raises(ForbiddenTransition, match=f"can't go from {old} to {new}"):
            change_status(db, message, new, "test")
        assert message.status == old
        assert added == []


def test_a_new_message_starts_as_received() -> None:
    db, added = session()
    message = Message(id=uuid4())
    record_received(db, message, "intake")
    assert message.status == Status.RECEIVED
    assert len(added) == 2


def test_a_message_from_us_starts_as_created() -> None:
    db, added = session()
    message = Message(id=uuid4())
    record_created(db, message, "outbound")
    assert (message.status, message.direction) == (Status.CREATED, "out")
    assert len(added) == 2


def test_the_database_knows_the_same_statuses() -> None:
    assert set(STATUSES) == set(Status) == set(TRANSITIONS) | set(OUTBOUND_TRANSITIONS)
