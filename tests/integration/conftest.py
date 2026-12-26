"""Real services for the integration tests: those of `make up`, or a database named by CI.

Each run gets a database of its own, so it never touches the data of the running stack.
"""

import os
import sys
from collections.abc import AsyncIterator
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from hub_common.db import Sessions, connect
from hub_common.migrate import migrate

ROOT = Path(__file__).parents[2]


def server_url() -> str:
    if url := os.environ.get("HUB_TEST_DATABASE_URL"):
        return url
    sys.path.insert(0, str(ROOT / "tools" / "stack"))
    from keys import read_env

    if not (ROOT / ".env").exists():
        pytest.exit("these tests need the running stack: run `make up` first", returncode=2)
    env = read_env(ROOT / ".env")
    return (
        f"postgresql+asyncpg://{env['POSTGRES_USER']}:{env['POSTGRES_PASSWORD']}"
        f"@127.0.0.1:{env['POSTGRES_PORT']}/{env['POSTGRES_DB']}"
    )


async def run_on_server(statement: str) -> None:
    """CREATE and DROP DATABASE can't run inside a transaction."""
    engine = create_async_engine(server_url(), isolation_level="AUTOCOMMIT")
    async with engine.connect() as connection:
        await connection.execute(text(statement))
    await engine.dispose()


@pytest.fixture(scope="session")
async def empty_database() -> AsyncIterator[str]:
    """The address of a new, empty database."""
    name = f"test_{uuid4().hex[:12]}"
    await run_on_server(f"CREATE DATABASE {name}")
    url = make_url(server_url()).set(database=name)
    yield url.render_as_string(hide_password=False)
    await run_on_server(f"DROP DATABASE {name} WITH (FORCE)")


@pytest.fixture(scope="session")
async def database(empty_database: str) -> str:
    """A database with all tables."""
    await migrate(empty_database)
    return empty_database


@pytest.fixture(scope="session")
async def sessions(database: str) -> AsyncIterator[Sessions]:
    engine, made = connect(database)
    yield made
    await engine.dispose()


@pytest.fixture
async def session(sessions: Sessions) -> AsyncIterator[AsyncSession]:
    async with sessions() as made:
        yield made
