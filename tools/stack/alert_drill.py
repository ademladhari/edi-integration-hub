"""Causes every alert for real and measures how long its email takes (`make alert-drill`).

It takes about 25 minutes, because some alerts wait for 10 or 15 minutes on purpose. It slows down
the pretend ERP, stops services, and puts all of it back at the end, also after an error.
`make alert-drill PART=messages` or `PART=services` does only one half, and `PART=partner` only the
three alerts about a single partner, in about 5 minutes.
"""

import asyncio
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Awaitable, Callable
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx

from confirm import confirm_all
from keys import ROOT, read_env
from send import log_in, upload, with_new_reference
from traffic import run as send_traffic
from traffic import switch_erp

ORDER = ROOT / "tests" / "samples" / "valid" / "messages" / "orders.edi"
MAPPINGS = ROOT / "mappings" / "partners"
GUEST = MAPPINGS / "partner-c"  # has an SFTP account, but normally no folder
JUNK = "not an entry (alert drill)"
SILENT_AFTER = 36  # seconds
CONFIRM_WITHIN = 18  # seconds
# A folder of its own: Compose would keep the real archive if this used the same one.
SMALL_DISK = """
services:
  intake:
    environment: {HUB_ARCHIVE: /small-archive}
    volumes:
      - {type: tmpfs, target: /small-archive, tmpfs: {size: 10000000}}
"""


class Drill:
    def __init__(self, http: httpx.AsyncClient) -> None:
        self.env = read_env(ROOT / ".env")
        self.http = http
        self.results: list[tuple[str, str, float]] = []
        self.name = f"{datetime.now():%d%H%M%S}"

    # --- Tools ------------------------------------------------------------------------------

    def url(self, service: str, path: str) -> str:
        return f"http://127.0.0.1:{self.env[f'{service}_PORT']}{path}"

    async def compose(self, *arguments: str, extra: str | None = None) -> None:
        files = ["--env-file", str(ROOT / ".env"), "-f", str(ROOT / "ops/docker-compose.yml")]
        if extra:
            files += ["-f", extra]
        command = ["docker", "compose", *files, *arguments]
        done = await asyncio.to_thread(subprocess.run, command, capture_output=True, text=True)
        if done.returncode:
            raise RuntimeError(done.stderr)

    async def email(self, alert: str, about: str, cause: str, start: float, limit: float) -> str:
        """Wait for the email about an alert. Returns its text."""
        while time.time() < start + limit:
            found = (await self.http.get(self.url("MAILPIT", "/api/v1/messages"))).json()
            for mail in found["messages"]:
                sent = datetime.fromisoformat(mail["Created"]).timestamp()
                if mail["Subject"] != f"ALERT: {alert}" or sent < start:
                    continue
                path = f"/api/v1/message/{mail['ID']}"
                text = str((await self.http.get(self.url("MAILPIT", path))).json()["Text"])
                if about in text:
                    self.results.append((alert, cause, sent - start))
                    print(f"{sent - start:6.0f} s  {alert}: {cause}", flush=True)
                    if f"/docs/runbook/{alert}.md" not in text:
                        raise RuntimeError(f"no link to the runbook in: {text}")
                    return text
            await asyncio.sleep(2)
        raise RuntimeError(f"no email about {alert} ({cause}) after {limit:.0f} s")

    async def active(self) -> list[dict[str, Any]]:
        found = await self.http.get(self.url("ALERTMANAGER", "/api/v2/alerts"))
        alerts: list[dict[str, Any]] = found.json()
        return alerts

    async def api(self, method: str, path: str, **options: Any) -> Any:
        headers = {"X-API-Key": self.env["API_KEY"]}
        response = await self.http.request(
            method, self.url("API", path), headers=headers, **options
        )
        return response.raise_for_status().json()

    async def rabbit(self, path: str, body: dict[str, Any]) -> Any:
        login = (self.env["RABBITMQ_USER"], self.env["RABBITMQ_PASSWORD"])
        response = await self.http.post(self.url("RABBITMQ_UI", path), json=body, auth=login)
        return response.raise_for_status().json()

    async def order(self, partner: str, number: str) -> None:
        data = ORDER.read_bytes().replace(b"PO-2026-1001", number.encode())
        data = with_new_reference(data, f"{self.name}{len(number):02d}D")
        async with log_in(partner, int(self.env["SFTP_PORT"])) as sftp:
            await upload(sftp, f"{number}.edi", data)

    async def rescue(self, action: str, partner: str, status: str, number: str) -> None:
        """Do what the runbook says: resend or reprocess the message of this drill."""
        query = {"partner": partner, "status": status, "number": number}
        found = await self.api("GET", "/api/messages", params=query)
        ids = [item["id"] for item in found["items"]]
        done = await self.api("POST", f"/api/messages/{action}", json={"ids": ids})
        if len(done["done"]) != 1:
            raise RuntimeError(f"{action} of {number}: {done}")

    # --- Causes -----------------------------------------------------------------------------

    async def refused_order(self) -> None:
        number = f"DRILL-DEAD-{self.name}"
        switch_erp(self.env["ERP_PORT"], {"refuse_numbers": [number]})
        start = time.time()
        await self.order("partner-a", number)
        await self.email("DeadLetterNotEmpty", "partner-a", "the ERP refuses an order", start, 180)
        switch_erp(self.env["ERP_PORT"], {"refuse_numbers": []})
        await self.rescue("resend", "partner-a", "DEAD", number)

    async def slow_erp(self) -> None:
        """After the refused order, which would get lost in the crowd."""
        await self.refused_order()
        switch_erp(self.env["ERP_PORT"], {"latency_ms": 8000})
        start = time.time()
        await asyncio.gather(
            self.email("QueueBacklogGrowing", "edi.mapped", "the ERP needs 8 s", start, 1200),
            self.email("DeliveryLatencyHigh", "Slow", "the ERP needs 8 s", start, 1200),
        )

    async def many_errors(self) -> None:
        start = time.time()
        await self.email("HighRejectRate", "partner-a", "every second file is broken", start, 1300)

    async def new_partner_without_a_mapping(self) -> None:
        GUEST.mkdir()
        text = f"name: Alert drill\nsilent_after_hours: {SILENT_AFTER / 3600}\n"
        text += f"confirm_within_hours: {CONFIRM_WITHIN / 3600}\n"
        (GUEST / "partner.yaml").write_text(text, "utf-8")
        await asyncio.sleep(5)  # intake looks every two seconds
        number = f"DRILL-FAIL-{self.name}"
        start = time.time()
        await self.order("partner-c", number)
        await asyncio.gather(
            self.email("MessagesFailed", "partner-c", "a mapping is missing", start, 240),
            self.email(
                "PartnerSilent", "partner-c", "nothing for longer than agreed",
                start + SILENT_AFTER, 300,
            ),
        )  # fmt: skip
        for name in ("orders.yaml", "products.csv", "units.csv", "ordrsp.yaml"):
            shutil.copy(MAPPINGS / "partner-a" / name, GUEST)
        await self.rescue("reprocess", "partner-c", "FAILED", number)
        start = time.time()  # the order arrives, and nobody confirms our answer to it
        cause = "the partner sends no CONTRL"
        await self.email("OutboundNotAcknowledged", "partner-c", cause, start, 1300)
        await confirm_all(["partner-c"])

    async def junk_in_a_queue(self) -> None:
        start = time.time()
        body = {"routing_key": "edi.mapped", "payload": JUNK}
        body |= {"payload_encoding": "string"}
        await self.rabbit("/api/exchanges/%2F/amq.default/publish", body | {"properties": {}})
        await self.email("PoisonQueueNotEmpty", "queue entry", "an unreadable entry", start, 240)
        take = {"count": 1, "ackmode": "ack_requeue_false", "encoding": "auto"}
        (entry,) = await self.rabbit("/api/queues/%2F/edi.poison/get", take)
        if entry["payload"] != JUNK:
            raise RuntimeError(f"took something else out of edi.poison: {entry['payload']}")

    async def no_sftp_server(self) -> None:
        start = time.time()
        await self.compose("stop", "sftp")
        text = await self.email("SftpPollFailing", "partner-a", "no SFTP server", start, 600)
        if "partner-b" not in text:
            raise RuntimeError(f"partner-b is missing in: {text}")

    async def no_delivery(self) -> None:
        start = time.time()
        await self.compose("stop", "delivery")
        await self.email("ServiceDown", "delivery is down", "delivery is stopped", start, 300)

    async def full_disk(self) -> None:
        """Intake gets a small disk of its own, so that we needn't fill the real one."""
        with tempfile.TemporaryDirectory() as folder:
            extra = Path(folder) / "small-disk.yml"
            extra.write_text(SMALL_DISK, "utf-8")
            await self.compose("up", "--detach", "--no-deps", "intake", extra=str(extra))
        await asyncio.sleep(20)
        start = time.time()
        fill = "head -c 9500000 /dev/zero > /small-archive/filler"
        await self.compose("exec", "-T", "intake", "sh", "-c", fill)
        await self.email("ArchiveDiskAlmostFull", "archive", "a small disk is 95% full", start, 600)

    async def no_database(self) -> None:
        """Intake can't live without it. But only the database may be reported."""
        start = time.time()
        await self.compose("stop", "postgres")
        text = await self.email("ServiceDown", "postgres is down", "PostgreSQL stops", start, 300)

        async def intake_is_held_back() -> bool:
            return any(
                alert["labels"]["alertname"] == "ServiceDown"
                and alert["labels"]["service"] == "intake"
                and alert["status"]["state"] == "suppressed"
                for alert in await self.active()
            )

        await until(intake_is_held_back, 120, "ServiceDown for intake was not held back")
        if "intake" in text:
            raise RuntimeError(f"the email also blames intake: {text}")
        print("         intake is down as well, and rightly not reported", flush=True)

    # --- All of it --------------------------------------------------------------------------

    async def trouble_with_messages(self) -> None:
        traffic = asyncio.create_task(send_traffic(30, rate=1, broken=0.5, calm=True))
        try:
            async with asyncio.TaskGroup() as group:
                group.create_task(self.slow_erp())
                group.create_task(self.many_errors())
                group.create_task(self.new_partner_without_a_mapping())
                group.create_task(self.junk_in_a_queue())
        finally:
            traffic.cancel()
            await asyncio.wait([traffic])
        switch_erp(self.env["ERP_PORT"], {"latency_ms": 0})

    async def trouble_with_services(self) -> None:
        # With the small disk, a file would be stored where it is soon gone. So none may come.
        await until(self.nothing_is_waiting, 300, "messages are still waiting")
        async with asyncio.TaskGroup() as group:
            group.create_task(self.no_sftp_server())
            group.create_task(self.no_delivery())
            group.create_task(self.full_disk())
        await self.compose("up", "--detach", "--wait")
        await self.no_database()

    async def run(self, part: str) -> None:
        if GUEST.exists():
            raise RuntimeError(f"{GUEST} exists, but this drill needs partner-c for itself")
        await self.quiet_start()
        try:
            if part == "partner":
                await self.new_partner_without_a_mapping()
            if part in ("all", "messages"):
                await self.trouble_with_messages()
            if part in ("all", "services"):
                await self.trouble_with_services()
        finally:
            off = {"failure_rate": 0, "latency_ms": 0, "outage": False, "refuse_numbers": []}
            switch_erp(self.env["ERP_PORT"], off)
            if GUEST.exists():
                shutil.rmtree(GUEST)
            await self.all_up_again()
            await asyncio.sleep(10)  # the last orders are being answered
            await confirm_all([])

    async def all_up_again(self) -> None:
        """Without the database, intake crashes again and again. Docker then waits up to a minute
        before the next try, which `up --wait` takes for broken. So start it by hand."""
        await self.compose("up", "--detach", "--wait", "postgres")
        await self.compose("restart", "intake")
        await self.compose("up", "--detach", "--wait")

    async def nothing_pending(self) -> bool:
        """An alert that already counts its minutes would come too soon."""
        query = {"query": 'ALERTS{alertstate="pending"}'}
        found = await self.http.get(self.url("PROMETHEUS", "/api/v1/query"), params=query)
        return not found.json()["data"]["result"]

    async def quiet_start(self) -> None:
        """No alert now, and none in the last minute. If one comes back within `group_interval`,
        Alertmanager takes it for the same one, and rightly sends no second email."""
        print("waiting until no alert is on its way, and then for a quiet minute", flush=True)
        await until(self.nothing_pending, 1200, "an alert has been pending for 20 minutes")
        for _ in range(8):
            if firing := [alert["labels"]["alertname"] for alert in await self.active()]:
                raise RuntimeError(f"first solve what is already wrong: {', '.join(firing)}")
            await asyncio.sleep(10)

    async def nothing_is_waiting(self) -> bool:
        query = {"status": ["RECEIVED", "VALIDATED", "MAPPED", "FAILED", "DEAD", "CREATED"]}
        return bool((await self.api("GET", "/api/messages", params=query))["total"] == 0)


async def until(check: Callable[[], Awaitable[bool]], limit: float, problem: str) -> None:
    end = time.time() + limit
    while not await check():
        if time.time() > end:
            raise RuntimeError(problem)
        await asyncio.sleep(2)


async def main(part: str) -> int:
    async with httpx.AsyncClient(timeout=30) as http:
        drill = Drill(http)
        await drill.run(part)
    print("\n| Alert | Cause | Email after |\n| --- | --- | --- |")
    for alert, cause, seconds in sorted(drill.results):
        print(f"| {alert} | {cause} | {seconds // 60:.0f} min {seconds % 60:02.0f} s |")
    return 0


if __name__ == "__main__":
    wanted = sys.argv[1] if len(sys.argv) > 1 else "all"
    if wanted not in ("all", "messages", "services", "partner"):
        sys.exit("choose one part: messages, services or partner")
    sys.exit(asyncio.run(main(wanted)))
