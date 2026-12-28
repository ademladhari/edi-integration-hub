"""Plays many partners at once: uploads at a given pace, takes the answers, confirms our responses.

Every partner has two SFTP connections of its own, one for each direction. If the server is away,
a partner tries again until it is back, as a real one would.
"""

import asyncio
import json
import time
from collections import Counter
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path

import asyncssh

from batches import File
from confirm import answer
from edi_core import Directory, parse, read_verdict
from send import log_in, upload

AGAIN = 2.0  # seconds until the next try
LOOK = 2.0  # seconds between two looks into an outbox
TROUBLE = (OSError, asyncssh.Error, asyncio.TimeoutError)


@dataclass(frozen=True, slots=True)
class Phase:
    """A part of the run with a steady rate."""

    name: str
    seconds: float
    rate: float
    """Messages per second."""


class Pace:
    """When the nth message is due, in seconds from the start."""

    def __init__(self, phases: list[Phase]) -> None:
        self.phases = phases

    def due(self, messages: int) -> float | None:
        """None if the run is over by then."""
        start, before = 0.0, 0.0
        for phase in self.phases:
            count = phase.seconds * phase.rate
            if messages < before + count:
                return start + (messages - before) / phase.rate
            start, before = start + phase.seconds, before + count
        return None


@dataclass(frozen=True, slots=True)
class Sent:
    file: File
    at: float
    """Seconds since 1970, when the upload was complete."""


class Simulator:
    def __init__(self, partners: list[str], port: int, directory: Directory) -> None:
        self._partners, self._port, self._directory = partners, port, directory
        self.sent: list[Sent] = []
        self.messages_sent = 0
        self.answers: Counter[tuple[str, str]] = Counter()
        """CONTRL files per partner and control reference."""
        self.accepted: dict[tuple[str, str], bool] = {}
        """Whether the last of them accepted the whole file."""
        self.confirmed = 0
        self.behind = 0.0
        """Seconds that this program is late itself. Then it is the bottleneck, not the hub."""
        self._queues: dict[str, asyncio.Queue[File]] = {p: asyncio.Queue() for p in partners}
        self._due: dict[str, float] = {}
        """Files that wait for their upload, and since when."""
        self._unfinished: dict[str, File] = {}
        """The upload that each partner is at. If the connection breaks, it goes on with this."""

    @asynccontextmanager
    async def running(self) -> AsyncIterator[None]:
        """Partners are at work inside this block. At its end, they stop at once."""
        async with asyncio.TaskGroup() as group:
            tasks = [
                group.create_task(self._forever(partner, work))
                for partner in self._partners
                for work in (self._upload_all, self._empty_outbox)
            ]
            try:
                yield
            finally:
                for task in tasks:
                    task.cancel()

    async def send(self, files: Iterable[File], pace: Pace) -> None:
        """Hand the files to their partners when they are due. Returns when all are uploaded."""
        start, messages = time.monotonic(), 0
        for file in files:
            due = pace.due(messages)
            if due is None:
                break
            wait = start + due - time.monotonic()
            self.behind = max(0.0, -wait)
            await asyncio.sleep(max(0.0, wait))
            self._due[file.name] = time.monotonic()
            self._queues[file.partner].put_nowait(file)
            messages += len(file.messages)
        await self.all_uploaded()

    def held_up(self, seconds: float) -> int:
        """Files that were due this long ago, and couldn't be uploaded yet."""
        latest = time.monotonic() - seconds
        return sum(due < latest for due in self._due.values())

    async def all_uploaded(self) -> None:
        for queue in self._queues.values():
            await queue.join()

    # --- One partner ------------------------------------------------------------------------

    async def _forever(
        self, partner: str, work: Callable[[str, asyncssh.SFTPClient], Awaitable[None]]
    ) -> None:
        while True:
            try:
                async with log_in(partner, self._port) as sftp:
                    await work(partner, sftp)
            except TROUBLE:
                await asyncio.sleep(AGAIN)

    async def _upload_all(self, partner: str, sftp: asyncssh.SFTPClient) -> None:
        queue = self._queues[partner]
        interrupted = partner in self._unfinished
        while True:
            if not interrupted:
                self._unfinished[partner] = await queue.get()
            file = self._unfinished[partner]
            if not (interrupted and await _has_arrived(sftp, file)):
                await upload(sftp, file.name, file.data)
            interrupted = False
            # Without the content, or an hour of traffic would fill the memory.
            self.sent.append(Sent(replace(file, data=b""), time.time()))
            self.messages_sent += len(file.messages)
            self._due.pop(file.name, None)
            del self._unfinished[partner]
            queue.task_done()

    async def _empty_outbox(self, partner: str, sftp: asyncssh.SFTPClient) -> None:
        while True:
            names = [str(name) for name in await sftp.listdir("/outbox")]
            for name in sorted(name for name in names if name.endswith(".edi")):
                async with sftp.open(f"/outbox/{name}", "rb") as remote:
                    data: object = await remote.read()
                assert isinstance(data, bytes)
                if name.startswith("ORDRSP_"):
                    reply = answer(data, self._directory, datetime.now())
                    await upload(sftp, name.replace("ORDRSP_", "CONTRL_"), reply)
                    self.confirmed += 1
                else:
                    self._note_answer(partner, data)
                await sftp.remove(f"/outbox/{name}")
            await asyncio.sleep(LOOK)

    def _note_answer(self, partner: str, data: bytes) -> None:
        (message,) = parse(data).messages
        verdict = read_verdict(message, self._directory)
        self.answers[partner, verdict.reference] += 1
        self.accepted[partner, verdict.reference] = verdict.accepted


async def _has_arrived(sftp: asyncssh.SFTPClient, file: File) -> bool:
    """The connection broke during an upload. Perhaps only the server's last answer got lost.
    Then a second upload would be a second file."""
    if await sftp.exists(f"/inbox/{file.name}"):
        return True
    moved = f"{Path(file.name).stem}."
    return any(str(name).startswith(moved) for name in await sftp.listdir("/inbox/processed"))


def write_list(sent: list[Sent], path: Path) -> None:
    """The generator's list: what was sent, when, and what the hub has to make of it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as lines:
        for one in sent:
            lines.write(json.dumps({"at": round(one.at, 3), **one.file.as_json()}) + "\n")
