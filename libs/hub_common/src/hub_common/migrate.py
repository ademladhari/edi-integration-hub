"""Brings the database to the newest version (`hub-migrate`). Every service runs it at start."""

import asyncio
import sys
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, text
from sqlalchemy.ext.asyncio import create_async_engine

from hub_common.settings import DatabaseSettings

LOCK = 7_346_001  # any fixed number: services that start together wait for each other


def config(connection: Connection | None = None) -> Config:
    """Alembic's settings, without a separate ini file."""
    made = Config()
    made.set_main_option("script_location", str(Path(__file__).parent / "migrations"))
    made.attributes["connection"] = connection
    return made


async def migrate(url: str, target: str = "head", down: bool = False) -> None:
    """Upgrade (or downgrade) to a version, in one transaction."""
    engine = create_async_engine(url)

    def run(connection: Connection) -> None:
        connection.execute(text("SELECT pg_advisory_xact_lock(:lock)"), {"lock": LOCK})
        (command.downgrade if down else command.upgrade)(config(connection), target)

    try:
        async with engine.begin() as connection:
            await connection.run_sync(run)
    finally:
        await engine.dispose()


def main() -> None:
    target = sys.argv[1] if len(sys.argv) > 1 else "head"
    asyncio.run(migrate(DatabaseSettings().database_url, target))


if __name__ == "__main__":
    main()
