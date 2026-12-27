"""One connection per partner, kept as long as it works. Against a real SFTP server."""

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path

import asyncssh
import pytest

from hub_common.sftp import Accounts, open_account
from tests.integration.conftest import SftpServer


class Door:
    """Forwards connections to the SFTP server, counts them, and can be shut."""

    def __init__(self, port: int) -> None:
        self._target, self.logins = port, 0
        self.at_once = 0
        self._writers: set[asyncio.StreamWriter] = set()
        self._server: asyncio.Server | None = None
        self.port = 0

    async def open(self) -> None:
        self._server = await asyncio.start_server(self._pass_on, "127.0.0.1", self.port)
        self.port = self._server.sockets[0].getsockname()[1]

    async def shut(self) -> None:
        """Like a server that stops: every connection breaks, and no new one is taken."""
        assert self._server
        self._server.close()
        for writer in list(self._writers):
            writer.close()
        await asyncio.sleep(0.1)

    async def _pass_on(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.logins += 1
        self.at_once += 1
        try:
            there, back = await asyncio.open_connection("127.0.0.1", self._target)
            self._writers |= {writer, back}
            both = [_copy(reader, back), _copy(there, writer)]
            await asyncio.wait(map(asyncio.ensure_future, both), return_when="FIRST_COMPLETED")
            for one in (writer, back):
                one.close()
        finally:
            self.at_once -= 1


async def _copy(source: asyncio.StreamReader, target: asyncio.StreamWriter) -> None:
    try:
        while data := await source.read(65536):
            target.write(data)
            await target.drain()
    except OSError:
        pass


@pytest.fixture
async def door(sftp_server: SftpServer) -> AsyncIterator[Door]:
    made = Door(sftp_server.settings.port)
    await made.open()
    yield made
    await made.shut()


@pytest.fixture
async def accounts(sftp_server: SftpServer, door: Door) -> AsyncIterator[Accounts]:
    made = Accounts(sftp_server.settings.model_copy(update={"port": door.port}))
    yield made
    await made.close()


def outbox(server: SftpServer, partner: str) -> Path:
    return server.add_account(partner) / "outbox"


async def put(accounts: Accounts, partner: str, name: str) -> None:
    async with accounts.open(partner) as files:
        await files.put_in_outbox(name, name.encode())


async def test_many_users_share_one_login(
    sftp_server: SftpServer, door: Door, accounts: Accounts
) -> None:
    folder = outbox(sftp_server, "sharer")
    await asyncio.gather(*(put(accounts, "sharer", f"{n}.edi") for n in range(30)))
    for n in range(30, 35):
        await put(accounts, "sharer", f"{n}.edi")
    assert door.logins == 1
    assert {file.name: file.read_text() for file in folder.iterdir()} == {
        f"{n}.edi": f"{n}.edi" for n in range(35)
    }


async def test_each_partner_only_sees_their_own_account(
    sftp_server: SftpServer, door: Door, accounts: Accounts
) -> None:
    folders = {name: outbox(sftp_server, name) for name in ("one", "two")}
    await asyncio.gather(*(put(accounts, name, f"for-{name}.edi") for name in folders))
    assert door.logins == 2
    for name, folder in folders.items():
        assert [file.name for file in folder.iterdir()] == [f"for-{name}.edi"]


async def test_after_the_server_was_away_it_logs_in_again(
    sftp_server: SftpServer, door: Door, accounts: Accounts
) -> None:
    folder = outbox(sftp_server, "patient")
    await put(accounts, "patient", "1.edi")
    await door.shut()
    with pytest.raises(ConnectionRefusedError):
        await put(accounts, "patient", "2.edi")
    await door.open()
    await put(accounts, "patient", "3.edi")
    assert sorted(file.name for file in folder.iterdir()) == ["1.edi", "3.edi"]


async def test_a_connection_that_breaks_while_in_use_is_not_used_again(
    sftp_server: SftpServer, door: Door, accounts: Accounts
) -> None:
    outbox(sftp_server, "unlucky")

    async def use() -> None:
        async with accounts.open("unlucky") as files:
            await door.shut()
            await files.put_in_outbox("1.edi", b"1")

    with pytest.raises((OSError, asyncssh.Error)):
        await use()
    await door.open()
    await put(accounts, "unlucky", "2.edi")
    assert door.logins == 2


async def test_trouble_that_is_not_the_connections_keeps_it(
    sftp_server: SftpServer, door: Door, accounts: Accounts
) -> None:
    outbox(sftp_server, "calm")

    async def use() -> None:
        async with accounts.open("calm"):
            raise ValueError("the database, for example")

    with pytest.raises(ValueError, match="database"):
        await use()
    await put(accounts, "calm", "1.edi")
    assert door.logins == 1


async def test_after_some_minutes_it_logs_in_again(sftp_server: SftpServer, door: Door) -> None:
    """Otherwise, a key that was withdrawn would work for as long as the service runs. Whoever is
    still at work with the old connection may finish."""
    folder = outbox(sftp_server, "rotated")
    settings = sftp_server.settings.model_copy(update={"port": door.port})
    accounts = Accounts(settings, longest=0.2)
    async with accounts.open("rotated") as old:
        await asyncio.sleep(0.3)
        await put(accounts, "rotated", "new.edi")
        assert door.logins == 2
        await old.put_in_outbox("old.edi", b"still works")
    await asyncio.sleep(0.1)
    assert door.at_once == 1, "the old connection is closed"
    assert {file.name for file in folder.iterdir()} == {"new.edi", "old.edi"}
    await accounts.close()
    await asyncio.sleep(0.1)
    assert door.at_once == 0


async def test_a_refused_login_is_an_error_and_the_next_one_works(
    sftp_server: SftpServer, door: Door, accounts: Accounts
) -> None:
    await door.shut()
    with pytest.raises(ConnectionRefusedError):
        await put(accounts, "late", "1.edi")
    await door.open()
    outbox(sftp_server, "late")
    await put(accounts, "late", "1.edi")


async def test_the_simple_way_logs_out_at_the_end(sftp_server: SftpServer, door: Door) -> None:
    outbox(sftp_server, "visitor")
    async with open_account(
        sftp_server.settings.model_copy(update={"port": door.port}), "visitor"
    ) as files:
        assert await files.finished_files() == []
        assert door.at_once == 1
    await asyncio.sleep(0.1)
    assert door.at_once == 0
