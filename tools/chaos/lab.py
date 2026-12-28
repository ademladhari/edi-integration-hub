"""What every failure test needs: steady traffic, a diary, a way to break things, and a count."""

import asyncio
import json
import subprocess
import time
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx

from batches import File, Generator, Mix, new_run
from catalog import sample_partners
from edi_core import load_directory
from keys import ROOT, read_env
from measure import clock_difference, read_journeys
from report import duration
from screenshots import take
from send import log_in, upload
from simulate import ENDLESS, settle, show
from simulator import Pace, Phase, Simulator
from verify import database, verify

RESULTS = ROOT / "docs" / "results" / "chaos"
OLD = 15.0  # seconds after which a message should long be finished
CALM = 30.0  # seconds of undisturbed traffic at the beginning
MIX = Mix(duplicates=0.02)

WAITING_FOR_HUB = """
    SELECT i.source_name AS name FROM interchanges i
    WHERE i.direction = 'in' AND starts_with(i.control_reference, %s) AND i.collected_at IS NOT NULL
"""
WAITING_IN_HUB = """
    SELECT count(*) AS number FROM messages
    WHERE created_at < now() - make_interval(secs => %s)
      AND (status = ANY('{RECEIVED,VALIDATED,MAPPED,CREATED,FAILED,DEAD}'))
"""


@dataclass(slots=True)
class Record:
    """What is saved about one experiment."""

    number: int
    title: str
    expected: str
    action: str
    started: str = ""
    diary: list[tuple[float, str]] = field(default_factory=list)
    """Seconds after the start, and what happened."""
    recovery_seconds: float | None = None
    """From the end of the fault until nothing older than 15 seconds was waiting."""
    count: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    screenshot: str = ""

    def path(self, folder: Path = RESULTS) -> Path:
        return folder / f"{self.number}.json"

    def save(self, folder: Path = RESULTS) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        text = json.dumps(asdict(self), indent=2, ensure_ascii=False)
        self.path(folder).write_bytes((text + "\n").encode())


async def time_to_calm(
    check: Callable[[], Awaitable[bool]], hold: float, limit: float, pause: float = 1
) -> float | None:
    """Seconds until something was so and stayed so for `hold` seconds. None after `limit`."""
    start, since, first = time.monotonic(), None, None
    while time.monotonic() - start < limit:
        fine, now = await check(), time.monotonic()
        first = first or now  # calm at the first look means: at once, whatever the look took
        since = (since or now) if fine else None
        if since and now - since >= hold:
            return since - first
        await asyncio.sleep(pause)
    return None


class Lab:
    def __init__(self, record: Record, rate: float, http: httpx.AsyncClient) -> None:
        self.env = read_env(ROOT / ".env")
        self.record, self.http, self._rate = record, http, rate
        now = datetime.now()
        self.run_name = new_run(now)
        self.partners = sample_partners()
        self.directory = load_directory(ROOT / "specs")
        self.generator = Generator(self.partners, self.run_name, MIX, now)
        self.simulator = Simulator(
            [partner.id for partner in self.partners], int(self.env["SFTP_PORT"]), self.directory
        )
        self._stopping = False
        self._start = time.time()
        record.started = f"{now:%Y-%m-%d %H:%M}"

    def note(self, text: str) -> None:
        seconds = time.time() - self._start
        self.record.diary.append((round(seconds, 1), text))
        print(f"  {seconds // 60:3.0f}:{seconds % 60:02.0f}  {text}", flush=True)

    # --- The whole experiment ---------------------------------------------------------------

    async def carry_out(self, experiment: "Callable[[Lab], Awaitable[None]]") -> Record:
        """Traffic before, during and after the fault. Then count, and take a picture."""
        await self.quiet()
        self._start = time.time()
        self.note(f"steady traffic, {self._rate:g} messages a second from partners A and B")
        async with self.simulator.running():
            pace = Pace([Phase("steady", 1e9, self._rate)])
            traffic = asyncio.create_task(self.simulator.send(self._files(), pace))
            await asyncio.sleep(CALM)
            try:
                await experiment(self)
                await asyncio.sleep(CALM)
            finally:
                self._stopping = True
            await asyncio.wait_for(traffic, 300)
            settled = await settle(self.env, self.simulator, 300)
        await self._list_emails()
        sent = [one.file for one in self.simulator.sent]
        result = await asyncio.to_thread(
            verify, self.env, self.run_name, sent, self.simulator.answers
        )
        self.record.count = show(result).splitlines()
        with database(self.env) as connection:
            ahead = clock_difference(connection)
            journeys = read_journeys(connection, self.run_name, self.simulator.sent, 0, ahead)
        slowest = max(one.seconds for one in journeys)
        self.record.count.insert(-1, f"{duration(slowest)} from upload to ERP for the slowest one")
        self.record.problems += result.problems[:50]
        if not settled:
            self.record.problems.append("after five minutes, messages were still on their way")
        await asyncio.sleep(20)  # Prometheus asks every few seconds, and the end should be visible
        (picture,) = await take(
            self.env, RESULTS, self._start - 30, time.time(), f"{self.record.number}-",
            {"hub-overview": 1180},
        )  # fmt: skip
        self.record.screenshot = picture.name
        self.record.save()
        print("\n".join(f"  {line}" for line in self.record.count), flush=True)
        return self.record

    def _files(self) -> Iterator[File]:
        for file in self.generator.files(ENDLESS):
            if self._stopping:
                return
            yield file

    async def quiet(self) -> None:
        """Start only if nothing is wrong yet, or it would be counted as part of the fault."""
        for _ in range(200):
            if not await self.active_alerts() and await self.waiting() == 0:
                return
            await asyncio.sleep(3)
        raise RuntimeError(f"first solve what is wrong already: {await self.active_alerts()}")

    # --- Breaking and repairing -------------------------------------------------------------

    async def compose(self, *arguments: str, extra: str | None = None) -> str:
        files = ["--env-file", str(ROOT / ".env"), "-f", str(ROOT / "ops/docker-compose.yml")]
        if extra:
            files += ["-f", extra]
        return await self.shell("docker", "compose", *files, *arguments)

    async def shell(self, *command: str) -> str:
        done = await asyncio.to_thread(
            subprocess.run, command, capture_output=True, text=True, encoding="utf-8"
        )
        if done.returncode:
            raise RuntimeError(f"{' '.join(command[-3:])}: {done.stderr[-2000:]}")
        return done.stdout

    async def api(self, method: str, path: str, **options: Any) -> Any:
        headers = {"X-API-Key": self.env["API_KEY"]}
        url = f"http://127.0.0.1:{self.env['API_PORT']}{path}"
        response = await self.http.request(method, url, headers=headers, **options)
        return response.raise_for_status().json()

    async def upload(self, partner: str, name: str, data: bytes) -> None:
        async with log_in(partner, int(self.env["SFTP_PORT"])) as sftp:
            await upload(sftp, name, data)

    # --- Watching ---------------------------------------------------------------------------

    async def active_alerts(self) -> list[str]:
        url = f"http://127.0.0.1:{self.env['ALERTMANAGER_PORT']}/api/v2/alerts"
        return [one["labels"]["alertname"] for one in (await self.http.get(url)).json()]

    async def emails(self) -> list[tuple[float, str, str]]:
        """Subjects and ids of the emails since the start, oldest first."""
        url = f"http://127.0.0.1:{self.env['MAILPIT_PORT']}/api/v1/messages?limit=100"
        found = []
        for mail in (await self.http.get(url)).json()["messages"]:
            sent = datetime.fromisoformat(mail["Created"]).timestamp()
            if sent >= self._start:
                found.append((sent - self._start, str(mail["Subject"]), str(mail["ID"])))
        return sorted(found)

    async def alert(self, name: str, limit: float) -> None:
        """Wait for the email about an alert: from here on, a person knows."""
        await self.until(lambda: self._has_come(name), limit, f"no email about {name}")

    async def _has_come(self, name: str) -> bool:
        return any(subject == f"ALERT: {name}" for _, subject, _ in await self.emails())

    async def _list_emails(self) -> None:
        for seconds, subject, _ in await self.emails():
            self.record.diary.append((round(seconds, 1), f"email: {subject}"))
        self.record.diary.sort()

    async def until(
        self, check: Callable[[], Awaitable[bool]], limit: float, problem: str
    ) -> float:
        """Wait until something is so. Returns the seconds that it took."""
        start = time.monotonic()
        while not await check():
            if time.monotonic() - start > limit:
                raise RuntimeError(problem)
            await asyncio.sleep(1)
        return time.monotonic() - start

    async def recovered(self, limit: float = 900) -> None:
        """The fault is over now. Wait until everything that was held up has arrived."""

        async def nothing_waits() -> bool:
            try:
                return await self.waiting() == 0
            except Exception:  # the database itself may still be starting
                return False

        # Right after a fault, nothing is old yet. So it has to stay calm for longer than that.
        took = await time_to_calm(nothing_waits, OLD + 5, limit)
        if took is None:
            raise RuntimeError("it did not recover")
        self.record.recovery_seconds = round(took, 1)
        self.note(
            f"recovered after {duration(took)}, and calm since then"
            if took
            else f"recovered: nothing was held up for more than {OLD:.0f} seconds"
        )

    async def waiting(self) -> int:
        """Messages and files that should be finished by now, wherever they are."""
        return await asyncio.to_thread(self._waiting)

    def _waiting(self) -> int:
        latest = time.time() - OLD
        uploaded = {one.file.name for one in self.simulator.sent if one.at < latest}
        with database(self.env) as connection:
            rows = connection.execute(WAITING_FOR_HUB, [self.run_name])
            missing = len(uploaded - {row["name"] for row in rows})
            row = connection.execute(WAITING_IN_HUB, [OLD]).fetchone()
        assert row
        return missing + int(row["number"]) + self.simulator.held_up(OLD)

    async def statuses(self, name: str) -> list[tuple[str, str, list[str]]]:
        """Status, document number and error codes of each message in files with this name."""
        query = """
            SELECT m.status, m.document_number AS number,
                   ARRAY(SELECT DISTINCT x ->> 'code'
                         FROM jsonb_array_elements(m.issues) x) AS codes
            FROM messages m JOIN interchanges i ON i.id = m.interchange_id
            WHERE i.source_name = %s ORDER BY i.received_at, m.position
        """

        def ask() -> list[tuple[str, str, list[str]]]:
            with database(self.env) as connection:
                rows = connection.execute(query, [name]).fetchall()
            return [(row["status"], row["number"], sorted(row["codes"])) for row in rows]

        return await asyncio.to_thread(ask)

    async def in_erp(self, number: str) -> int:
        """How often the ERP has a document with this number."""
        url = f"http://127.0.0.1:{self.env['ERP_PORT']}/documents/numbers"
        rows = (await self.http.get(url, params={"part": number})).json()
        return sum(row["copies"] for row in rows if row["number"] == number)

    def expect(self, right: bool, text: str) -> None:
        """Note a check of this experiment, and whether it held."""
        self.note(f"{'as expected' if right else 'NOT as expected'}: {text}")
        if not right:
            self.record.problems.append(text)
