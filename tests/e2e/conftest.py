"""The whole running stack, used from outside like a partner and an operator would."""

import asyncio
import subprocess
import sys
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

import asyncssh
import psycopg
import pytest
from psycopg.rows import dict_row

ROOT = Path(__file__).parents[2]
SAMPLES = ROOT / "tests" / "samples"
sys.path.insert(0, str(ROOT / "tools" / "stack"))

from confirm import confirm_all  # noqa: E402
from keys import read_env  # noqa: E402
from stuck import solve_all  # noqa: E402

UPLOADS_AT_ONCE = 8


async def eventually[T](check: Callable[[], Awaitable[T]], timeout: float = 60) -> T:
    """Repeat a check until it stops failing. The last failure is the one reported."""
    end = asyncio.get_running_loop().time() + timeout
    while True:
        try:
            return await check()
        except AssertionError:
            if asyncio.get_running_loop().time() > end:
                raise
            await asyncio.sleep(0.3)


@dataclass(frozen=True)
class Stack:
    env: Mapping[str, str]

    def compose(self, *arguments: str) -> None:
        """Run a docker compose command, such as stopping one service."""
        files = ["--env-file", str(ROOT / ".env"), "-f", str(ROOT / "ops/docker-compose.yml")]
        command = ["docker", "compose", *files, *arguments]
        done = subprocess.run(command, capture_output=True, text=True, check=False)
        assert done.returncode == 0, done.stderr

    def rows(self, query: str, *values: object) -> list[dict[str, Any]]:
        """Ask the hub's database."""
        with psycopg.connect(
            host="127.0.0.1",
            port=self.env["POSTGRES_PORT"],
            user=self.env["POSTGRES_USER"],
            password=self.env["POSTGRES_PASSWORD"],
            dbname=self.env["POSTGRES_DB"],
            row_factory=dict_row,
        ) as connection:
            return connection.execute(query, values).fetchall()

    def statuses(self, run: str) -> dict[str, int]:
        """How many messages of this test's files are in each status."""
        found = self.rows(
            "SELECT m.status, count(*) FROM messages m JOIN interchanges i"
            " ON i.id = m.interchange_id WHERE i.source_name LIKE %s GROUP BY m.status",
            f"%{run}%",
        )
        return {row["status"]: row["count"] for row in found}


class Partner:
    """A trading partner with their own SFTP client."""

    def __init__(self, client: asyncssh.SFTPClient) -> None:
        self.sftp = client

    async def upload(self, name: str, data: bytes) -> None:
        """Upload under a temporary name, then rename: the rule every partner follows."""
        async with self.sftp.open(f"/inbox/{name}.tmp", "wb") as file:
            await file.write(data)
        await self.sftp.posix_rename(f"/inbox/{name}.tmp", f"/inbox/{name}")

    async def upload_all(self, files: Mapping[str, bytes]) -> None:
        limit = asyncio.Semaphore(UPLOADS_AT_ONCE)

        async def one(name: str, data: bytes) -> None:
            async with limit:
                await self.upload(name, data)

        await asyncio.gather(*(one(name, data) for name, data in files.items()))

    async def files(self, folder: str, run: str) -> list[str]:
        return sorted(str(n) for n in await self.sftp.listdir(folder) if run in str(n))


@pytest.fixture(scope="session")
def stack() -> Stack:
    if not (ROOT / ".env").exists():
        pytest.exit("these tests need the running stack: run `make up` first", returncode=2)
    return Stack(read_env(ROOT / ".env"))


@pytest.fixture(scope="session", autouse=True)
def nothing_is_left_behind(stack: Stack) -> Iterator[None]:
    """No dead messages, and an answer to each of our order responses. Otherwise alerts go on."""
    yield
    asyncio.run(settle())


async def settle() -> None:
    await asyncio.to_thread(solve_all)
    await asyncio.sleep(8)  # deliver them, and get the responses to the last orders
    await confirm_all([])


@pytest.fixture
def run() -> str:
    """A name for this test's files, so tests don't see each other's."""
    return f"t{uuid4().hex[:10]}"


async def log_in(stack: Stack, name: str) -> AsyncIterator[Partner]:
    async with (
        asyncssh.connect(
            "127.0.0.1",
            int(stack.env["SFTP_PORT"]),
            username=name,
            client_keys=[str(ROOT / "keys" / name)],
            known_hosts=str(ROOT / "keys" / "known_hosts"),
            config=None,
            agent_path=None,
        ) as connection,
        connection.start_sftp_client() as client,
    ):
        yield Partner(client)


@pytest.fixture
async def partner_a(stack: Stack) -> AsyncIterator[Partner]:
    async for partner in log_in(stack, "partner-a"):
        yield partner


@pytest.fixture
async def partner_c(stack: Stack) -> AsyncIterator[Partner]:
    async for partner in log_in(stack, "partner-c"):
        yield partner
