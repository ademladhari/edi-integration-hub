"""Queries that run for every file, or every few seconds, must not read whole tables.

They all work without an index, and are fast on a new hub. The load test showed what happens
later: see step 21 in docs/decisions.md.
"""

from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any, cast
from uuid import uuid4

import pytest
from sqlalchemy import event, select, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from hub_api import queries
from hub_common.models import Message
from hub_common.sftp import RemoteFile
from hub_intake.service import Intake
from hub_processor import service as processor

ROWS = 20_000
FILL = (
    """INSERT INTO partners (id, name) SELECT 'busy-' || n, 'Busy' FROM generate_series(0, 8) n""",
    """INSERT INTO partners (id, name) VALUES ('quiet', 'Never sent anything')""",
    f"""INSERT INTO interchanges (id, partner_id, control_reference, sha256, archive_path, size,
                                  source_name, source_modified, collected_at, received_at)
        SELECT gen_random_uuid(), 'busy-' || n % 9, 'X' || n, md5(n::text), '', 1, n || '.edi', n,
               now(), now() - n * interval '1 second' FROM generate_series(1, {ROWS}) n""",
    """INSERT INTO messages (id, interchange_id, position, partner_id, status, version, created_at)
       SELECT gen_random_uuid(), id, 1, partner_id, 'DELIVERED', 1, received_at
       FROM interchanges WHERE control_reference LIKE 'X%'""",
    "ANALYZE partners, interchanges, messages",
)


class Recorded:
    """A session on full tables. Remembers its queries, and undoes everything at the end."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.statements: list[tuple[str, Any]] = []

    async def plans(self) -> dict[str, str]:
        """How PostgreSQL would carry out each of them."""
        found, connection = {}, await self.session.connection()
        for statement, parameters in list(self.statements):
            if statement.startswith(("SELECT", "UPDATE")):
                rows = await connection.exec_driver_sql(f"EXPLAIN {statement}", parameters)
                found[statement] = "\n".join(row[0] for row in rows)
        return found


@pytest.fixture
async def recorded(database: str) -> AsyncIterator[Recorded]:
    engine = create_async_engine(database)
    async with engine.connect() as connection:
        for statement in FILL:
            await connection.execute(text(statement))
        async with AsyncSession(connection, expire_on_commit=False) as session:
            made = Recorded(session)

            def remember(*arguments: Any) -> None:
                made.statements.append((arguments[2], arguments[3]))

            event.listen(engine.sync_engine, "before_cursor_execute", remember)
            yield made
        await connection.rollback()
    await engine.dispose()


async def collect(session: AsyncSession) -> None:
    intake = Intake(cast(Any, None), cast(Any, None), cast(Any, None), cast(Any, None), 1)
    file = RemoteFile("new.edi", 1, 1)
    await intake._record(session, "busy-1", file, b"", "abc", "")


async def describe_copies(session: AsyncSession) -> None:
    message = await session.scalar(select(Message).limit(1))
    assert message
    await processor._describe_copies(session, message)


async def find_ours(session: AsyncSession) -> None:
    assert await processor._sent_message(session, "busy-1", str(uuid4())) is None


@pytest.mark.parametrize(
    ("query", "index"),
    [
        (collect, "ix_interchanges_uncollected"),
        (describe_copies, "ix_interchanges_duplicate_of"),
        (find_ours, "uq_interchanges_original"),
        (queries.last_messages, "ix_messages_partner_id_direction_created_at"),
        (queries.open_messages, "ix_messages_status_updated_at"),
        (queries.oldest_unconfirmed, "ix_messages_status_updated_at"),
        (queries.refused_by_partners, "ix_messages_status_updated_at"),
    ],
)
async def test_a_regular_query_uses_an_index(
    recorded: Recorded, query: Callable[[AsyncSession], Awaitable[object]], index: str
) -> None:
    await query(recorded.session)
    plans = await recorded.plans()
    assert any(index in plan for plan in plans.values()), plans
    for statement, plan in plans.items():
        if "LIMIT $1" not in statement or "WHERE" in statement:  # not the test's own query
            assert "Seq Scan on interchanges" not in plan, statement
            assert "Seq Scan on messages" not in plan, statement
