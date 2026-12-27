"""Access to the partners' SFTP accounts."""

import asyncio
import logging
import time
from collections import defaultdict
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass

import asyncssh

from hub_common.settings import SftpSettings

INBOX, PROCESSED, OUTBOX = "/inbox", "/inbox/processed", "/outbox"
TIMEOUT = 15  # seconds
LOGINS_AT_ONCE = 4  # an SFTP server starts to refuse them at ten

logging.getLogger("asyncssh").setLevel(logging.WARNING)


@dataclass(frozen=True, slots=True)
class RemoteFile:
    """A finished file in a partner's inbox."""

    name: str
    size: int
    modified: int


class PartnerFiles:
    """What the hub does in one partner's account."""

    def __init__(self, client: asyncssh.SFTPClient) -> None:
        self._client = client

    async def finished_files(self) -> list[RemoteFile]:
        """Files ending in .edi, oldest first. Uploads in progress end in .tmp."""
        found = []
        for entry in await self._client.readdir(INBOX):
            name, attributes = str(entry.filename), entry.attrs
            regular = attributes.type == asyncssh.FILEXFER_TYPE_REGULAR
            if regular and name.lower().endswith(".edi"):
                found.append(RemoteFile(name, attributes.size or 0, int(attributes.mtime or 0)))
        return sorted(found, key=lambda file: (file.modified, file.name))

    async def read(self, file: RemoteFile) -> bytes:
        async with self._client.open(f"{INBOX}/{file.name}", "rb") as remote:
            data: object = await remote.read()
        assert isinstance(data, bytes)
        return data

    async def move_to_processed(self, file: RemoteFile, new_name: str) -> None:
        await self._client.posix_rename(f"{INBOX}/{file.name}", f"{PROCESSED}/{new_name}")

    async def put_in_outbox(self, name: str, data: bytes) -> None:
        """Write under a temporary name first, so the partner never sees half a file."""
        temporary = f"{OUTBOX}/{name}.tmp"
        async with self._client.open(temporary, "wb") as remote:
            await remote.write(data)
        await self._client.posix_rename(temporary, f"{OUTBOX}/{name}")


type OpenAccount = Callable[[str], AbstractAsyncContextManager[PartnerFiles]]
"""Logs in to the account of the partner with that name."""


@asynccontextmanager
async def open_account(settings: SftpSettings, partner: str) -> AsyncIterator[PartnerFiles]:
    """Log in to a partner's account with the hub's key, and log out at the end."""
    login = await _log_in(settings, partner)
    try:
        yield login.files
    finally:
        await login.close()


@dataclass(slots=True, eq=False)
class _Login:
    connection: asyncssh.SSHClientConnection
    files: PartnerFiles
    since: float
    users: int = 0
    retired: bool = False

    async def close(self) -> None:
        self.connection.close()
        await self.connection.wait_closed()


async def _log_in(settings: SftpSettings, partner: str) -> _Login:
    connection = await asyncssh.connect(
        settings.host,
        settings.port,
        username=partner,
        client_keys=[str(settings.key)],
        known_hosts=str(settings.known_hosts),
        config=None,
        agent_path=None,
        connect_timeout=TIMEOUT,
        login_timeout=TIMEOUT,
        keepalive_interval=TIMEOUT,
    )
    try:
        # A partner may use any bytes in a file name. An odd one must not block the others.
        client = await connection.start_sftp_client(path_errors="surrogateescape")
    except BaseException:
        connection.close()
        raise
    return _Login(connection, PartnerFiles(client), time.monotonic())


class Accounts:
    """Logs in once per partner and keeps the connection, for all who need it.

    A login takes far longer than a small file, and an SFTP server turns new connections away if
    too many come at once (see step 21 in docs/decisions.md). After an error, the next user logs
    in again. After some minutes as well, so that a key or an account that was withdrawn doesn't
    stay in use.
    """

    def __init__(self, settings: SftpSettings, longest: float = 300) -> None:
        self._settings, self._longest = settings, longest
        self._logins: dict[str, _Login] = {}
        self._locks: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._at_once = asyncio.Semaphore(LOGINS_AT_ONCE)

    @asynccontextmanager
    async def open(self, partner: str) -> AsyncIterator[PartnerFiles]:
        login = await self._get(partner)
        try:
            yield login.files
        except (OSError, asyncssh.Error):
            self._retire(partner, login)
            raise
        finally:
            login.users -= 1
            if login.retired and not login.users:
                await login.close()

    async def _get(self, partner: str) -> _Login:
        """A connection that works, with one user more. Others wait here for the same login."""
        async with self._locks[partner]:
            login = self._logins.get(partner)
            if login and self._is_worn(login):
                self._retire(partner, login)
                if not login.users:
                    await login.close()
                login = None
            if login is None:
                async with self._at_once:
                    login = await _log_in(self._settings, partner)
                self._logins[partner] = login
            login.users += 1
            return login

    def _is_worn(self, login: _Login) -> bool:
        return login.connection.is_closed() or time.monotonic() - login.since > self._longest

    def _retire(self, partner: str, login: _Login) -> None:
        """No new users for this one. The last of its users closes it."""
        login.retired = True
        if self._logins.get(partner) is login:
            del self._logins[partner]

    async def close(self) -> None:
        logins = list(self._logins.values())
        self._logins.clear()
        for login in logins:
            await login.close()
