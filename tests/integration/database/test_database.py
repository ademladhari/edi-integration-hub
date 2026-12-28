"""Migrations and the promises that the tables themselves keep, on a real PostgreSQL."""

import asyncio
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from sqlalchemy import Connection, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm.exc import StaleDataError

from hub_common.db import Sessions
from hub_common.lifecycle import Status, change_status, record_received
from hub_common.migrate import migrate
from hub_common.models import (
    Base,
    Interchange,
    Message,
    MessageEvent,
    Partner,
    control_references,
)
from hub_common.partners import PartnerFolder, save_partners


async def objects_in(url: str) -> set[str]:
    engine = create_async_engine(url)
    async with engine.connect() as connection:
        names = await connection.scalars(
            text("SELECT relname FROM pg_class WHERE relnamespace = 'public'::regnamespace")
        )
        found = set(names)
    await engine.dispose()
    return found


async def test_migrations_go_up_and_down_again(empty_database: str) -> None:
    await migrate(empty_database)
    assert {"messages", "interchanges", "control_references"} <= await objects_in(empty_database)
    await migrate(empty_database, "base", down=True)
    assert await objects_in(empty_database) == {"alembic_version", "alembic_version_pkc"}
    await migrate(empty_database)


async def test_services_that_start_together_can_all_migrate(empty_database: str) -> None:
    await migrate(empty_database, "base", down=True)
    await asyncio.gather(*(migrate(empty_database) for _ in range(5)))


async def test_older_despatch_advices_keep_their_order(empty_database: str) -> None:
    """Migration 0002 fills the new column for messages that are already there."""
    await migrate(empty_database, "0001", down=True)
    engine = create_async_engine(empty_database)
    async with engine.begin() as connection:
        await connection.execute(text("INSERT INTO partners (id, name) VALUES ('old', 'Old')"))
        file = uuid4()
        await connection.execute(
            text(
                "INSERT INTO interchanges (id, partner_id, control_reference, sha256, archive_path,"
                " size, source_name, source_modified) VALUES (:id, 'old', 'R', 'x', 'x', 1, 'x', 0)"
            ),
            {"id": file},
        )
        for position, kind, order in ((1, "DESADV", "PO-1"), (2, "DESADV", ""), (3, "ORDERS", "P")):
            await connection.execute(
                text(
                    "INSERT INTO messages (id, interchange_id, position, partner_id, message_type,"
                    " order_number, status, version)"
                    " VALUES (:id, :file, :position, 'old', :kind, :order, 'MAPPED', 1)"
                ),
                {"id": uuid4(), "file": file, "position": position, "kind": kind, "order": order},
            )
    await migrate(empty_database)
    async with engine.begin() as connection:
        found = await connection.scalars(
            text("SELECT despatched_orders FROM messages ORDER BY position")
        )
        assert list(found) == [["PO-1"], [], []]
        for table in ("messages", "interchanges", "partners"):
            await connection.execute(text(f"DELETE FROM {table}"))
    await engine.dispose()


async def test_the_models_match_the_migrations(database: str) -> None:
    def differences(connection: Connection) -> list[Any]:
        return list(compare_metadata(MigrationContext.configure(connection), Base.metadata))

    engine = create_async_engine(database)
    async with engine.connect() as connection:
        assert await connection.run_sync(differences) == []
        assert (await connection.scalar(select(func.nextval(control_references.name)))) == 1
    await engine.dispose()


# --- Rules in the tables --------------------------------------------------------------------


@pytest.fixture
async def partner(session: AsyncSession) -> str:
    made = Partner(id=f"partner-{uuid4().hex[:8]}", name="Test partner")
    session.add(made)
    await session.commit()
    return made.id


async def test_a_partner_with_a_broken_file_stays_as_it_was(
    session: AsyncSession, partner: str
) -> None:
    other = f"partner-{uuid4().hex[:8]}"
    folder = PartnerFolder(other, "Other", True, Path())
    await save_partners(session, [folder], [partner])
    await session.commit()
    assert (await session.get_one(Partner, partner, populate_existing=True)).active
    await save_partners(session, [folder], [])  # now the folder is really gone
    await session.commit()
    assert not (await session.get_one(Partner, partner, populate_existing=True)).active


def interchange(partner: str, reference: str = "REF1", sha256: str = "a" * 64) -> Interchange:
    return Interchange(
        id=uuid4(),
        partner_id=partner,
        control_reference=reference,
        sha256=sha256,
        archive_path="x",
        size=1,
        source_name="x.edi",
        source_modified=0,
    )


async def test_a_file_is_stored_as_an_original_only_once(
    session: AsyncSession, partner: str
) -> None:
    first = interchange(partner)
    original = first.id
    session.add(first)
    await session.commit()
    session.add(interchange(partner))
    with pytest.raises(IntegrityError, match="uq_interchanges_original"):
        await session.commit()
    await session.rollback()
    for _ in range(2):  # any number of copies can be recorded as such
        copy = interchange(partner)
        copy.duplicate_of = original
        session.add(copy)
    session.add(interchange(partner, reference="REF2"))
    session.add(interchange(partner, sha256="b" * 64))
    await session.commit()


async def stored_message(session: AsyncSession, partner: str) -> Message:
    file = interchange(partner, reference=uuid4().hex)
    session.add(file)
    await session.flush()
    message = Message(id=uuid4(), interchange_id=file.id, position=1, partner_id=partner)
    record_received(session, message, "test")
    await session.commit()
    return message


async def test_every_change_is_in_the_history(session: AsyncSession, partner: str) -> None:
    message = await stored_message(session, partner)
    change_status(session, message, Status.VALIDATED, "processor", {"warnings": 1})
    change_status(session, message, Status.MAPPED, "processor")
    await session.commit()
    events = await session.scalars(
        select(MessageEvent).where(MessageEvent.message_id == message.id).order_by(MessageEvent.id)
    )
    assert [(e.from_status, e.to_status, e.detail) for e in events] == [
        (None, "RECEIVED", {}),
        ("RECEIVED", "VALIDATED", {"warnings": 1}),
        ("VALIDATED", "MAPPED", {}),
    ]


async def test_two_services_cannot_overwrite_each_other(
    sessions: Sessions, session: AsyncSession, partner: str
) -> None:
    message = await stored_message(session, partner)
    async with sessions() as one, sessions() as two:
        seen_by_one = await one.get_one(Message, message.id)
        seen_by_two = await two.get_one(Message, message.id)
        change_status(one, seen_by_one, Status.VALIDATED, "one")
        await one.commit()
        change_status(two, seen_by_two, Status.REJECTED, "two")
        with pytest.raises(StaleDataError):
            await two.commit()
    async with sessions() as check:
        assert (await check.get_one(Message, message.id)).status == Status.VALIDATED
        history = select(func.count()).where(MessageEvent.message_id == message.id)
        assert await check.scalar(history) == 2  # the losing change left no trace


async def test_an_unknown_status_is_refused(session: AsyncSession, partner: str) -> None:
    message = await stored_message(session, partner)
    message.status = "LOST"
    with pytest.raises(IntegrityError, match="ck_messages_status"):
        await session.commit()
