"""Access to the partners' SFTP accounts."""

import logging
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass

import asyncssh

from hub_common.settings import SftpSettings

INBOX, PROCESSED, OUTBOX = "/inbox", "/inbox/processed", "/outbox"
TIMEOUT = 15  # seconds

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
    """Log in to a partner's account with the hub's key."""
    async with (
        asyncssh.connect(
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
        ) as connection,
        # A partner may use any bytes in a file name. An odd one must not block the others.
        connection.start_sftp_client(path_errors="surrogateescape") as client,
    ):
        yield PartnerFiles(client)
