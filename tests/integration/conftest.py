"""Real services for the integration tests: those of `make up`, or a database named by CI.

Each run gets a database of its own, so it never touches the data of the running stack.
"""

import base64
import json
import os
import sys
import urllib.request
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from pathlib import Path
from uuid import uuid4

import asyncssh
import pytest
from aio_pika.abc import AbstractChannel
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from hub_common import queues
from hub_common.db import Sessions, connect
from hub_common.migrate import migrate
from hub_common.settings import HubSettings, SftpSettings

ROOT = Path(__file__).parents[2]


def stack_settings() -> dict[str, str]:
    """The settings of the running stack."""
    sys.path.insert(0, str(ROOT / "tools" / "stack"))
    from keys import read_env

    if not (ROOT / ".env").exists():
        pytest.exit("these tests need the running stack: run `make up` first", returncode=2)
    return read_env(ROOT / ".env")


def server_url() -> str:
    if url := os.environ.get("HUB_TEST_DATABASE_URL"):
        return url
    env = stack_settings()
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


# --- Broker ---------------------------------------------------------------------------------


@pytest.fixture(scope="session")
def broker_url() -> Iterator[str]:
    """The address of a new virtual host, so the tests don't meet the stack's own services."""
    env = stack_settings()
    user, password = env["RABBITMQ_USER"], env["RABBITMQ_PASSWORD"]
    vhost = f"test-{uuid4().hex[:12]}"

    def call(method: str, path: str, body: object = None) -> None:
        request = urllib.request.Request(
            f"http://127.0.0.1:{env['RABBITMQ_UI_PORT']}/api/{path}",
            json.dumps(body).encode() if body else None,
            {"Content-Type": "application/json"},
            method=method,
        )
        token = base64.b64encode(f"{user}:{password}".encode()).decode()
        request.add_header("Authorization", f"Basic {token}")
        urllib.request.urlopen(request, timeout=10).close()

    call("PUT", f"vhosts/{vhost}")
    call("PUT", f"permissions/{vhost}/{user}", {"configure": ".*", "write": ".*", "read": ".*"})
    yield f"amqp://{user}:{password}@127.0.0.1:{env['RABBITMQ_PORT']}/{vhost}"
    call("DELETE", f"vhosts/{vhost}")


@pytest.fixture(scope="session")
def settings(
    database: str, broker_url: str, tmp_path_factory: pytest.TempPathFactory
) -> HubSettings:
    """Settings for services under test, with short waits."""
    return HubSettings(
        database_url=database,
        broker_url=broker_url,
        specs=ROOT / "specs",
        mappings=ROOT / "mappings",
        archive=tmp_path_factory.mktemp("archive"),
        retry_seconds=0.1,
        retry_max_seconds=0.3,
        delivery_limit=4,
    )


@pytest.fixture
async def channel(settings: HubSettings) -> AsyncIterator[AbstractChannel]:
    """A channel with all queues declared and empty."""
    connection = await queues.connect(settings.broker_url)
    made = await connection.channel(publisher_confirms=True)
    await queues.declare(made, settings)
    for name in (queues.RECEIVED, queues.MAPPED, queues.DEAD, queues.POISON):
        await (await made.get_queue(name)).purge()
    yield made
    await connection.close()


async def drain(channel: AbstractChannel, name: str) -> list[dict[str, str]]:
    """Take everything out of a queue."""
    queue = await channel.get_queue(name)
    found = []
    while message := await queue.get(fail=False):
        found.append(json.loads(message.body))
        await message.ack()
    return found


# --- Partners' SFTP server ------------------------------------------------------------------


class SftpServer:
    """A real SFTP server in this process. Each account has its own folder on disk."""

    def __init__(self, root: Path, settings: SftpSettings) -> None:
        self.root, self.settings = root, settings

    def add_account(self, partner: str) -> Path:
        for folder in ("inbox/processed", "outbox"):
            (self.root / partner / folder).mkdir(parents=True, exist_ok=True)
        return self.root / partner


@pytest.fixture(scope="session")
async def sftp_server(tmp_path_factory: pytest.TempPathFactory) -> AsyncIterator[SftpServer]:
    keys = tmp_path_factory.mktemp("keys")
    root = tmp_path_factory.mktemp("sftp")
    host_key = asyncssh.generate_private_key("ssh-ed25519")
    hub_key = asyncssh.generate_private_key("ssh-ed25519")
    hub_key.write_private_key(keys / "hub")
    (keys / "authorized").write_bytes(hub_key.export_public_key())
    (keys / "known_hosts").write_bytes(b"* " + host_key.export_public_key())

    def in_own_folder(channel: asyncssh.SSHServerChannel[bytes]) -> asyncssh.SFTPServer:
        user = channel.get_connection().get_extra_info("username")
        folder = str(root / user)
        if sys.platform == "win32":  # asyncssh wants a local path as text there, and as bytes here
            return asyncssh.SFTPServer(channel, chroot=folder)
        return asyncssh.SFTPServer(channel, chroot=folder.encode())

    server = await asyncssh.listen(
        "127.0.0.1",
        0,
        server_host_keys=[host_key],
        authorized_client_keys=str(keys / "authorized"),
        sftp_factory=in_own_folder,
    )
    settings = SftpSettings(
        host="127.0.0.1",
        port=server.get_port(),
        key=keys / "hub",
        known_hosts=keys / "known_hosts",
    )
    yield SftpServer(root, settings)
    server.close()
    await server.wait_closed()


# --- Crashes --------------------------------------------------------------------------------


class Crash(BaseException):
    """Stops the service like a kill would: no ordinary error handling catches it."""


def crash_instead(monkeypatch: pytest.MonkeyPatch, target: object, name: str, after: bool) -> None:
    """Crash once, right before or right after a step."""
    real: Callable[..., Awaitable[object]] = getattr(target, name)

    async def step(*args: object, **kwargs: object) -> object:
        monkeypatch.setattr(target, name, real)
        if after:
            await real(*args, **kwargs)
        raise Crash

    monkeypatch.setattr(target, name, step)
