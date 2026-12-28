"""Writes down every few seconds how the stack is doing: queues, processor time and memory."""

import asyncio
import base64
import csv
import json
import os
import re
import subprocess
import time
import urllib.request
from collections import Counter
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import psutil
import psycopg

EVERY = 10.0  # seconds
QUEUES = ("edi.received", "edi.mapped", "edi.dead", "edi.poison")
PROJECT = os.environ.get("COMPOSE_PROJECT_NAME", "edi-hub")
CONTAINER = re.compile(re.escape(PROJECT) + r"-([a-z][a-z-]*)-\d+")
SERVICES = ("intake", "processor", "delivery", "outbound", "api")
UNITS = {"B": 1, "KiB": 2**10, "MiB": 2**20, "GiB": 2**30}
ARRIVED = """
    SELECT count(*) AS files FROM interchanges WHERE direction = 'in' AND received_at >= %s
"""


def read_size(text: str) -> float:
    """The number before the slash in "73.35MiB / 256MiB", in bytes."""
    used = text.split("/")[0].strip()
    unit = next(unit for unit in ("KiB", "MiB", "GiB", "B") if used.endswith(unit))
    return float(used.removesuffix(unit)) * UNITS[unit]


async def container_loads() -> dict[str, tuple[float, float]]:
    """Processor in percent of one core, and memory in MB, for each service. Takes two seconds."""
    process = await asyncio.create_subprocess_exec(
        *("docker", "stats", "--no-stream", "--format", "{{json .}}"),
        stdout=asyncio.subprocess.PIPE,
    )
    out, _ = await process.communicate()
    found: dict[str, tuple[float, float]] = {}
    for line in out.decode().splitlines():
        row = json.loads(line)
        if match := CONTAINER.fullmatch(row["Name"]):
            service = match[1]
            memory = read_size(row["MemUsage"]) / 2**20
            load, before = float(row["CPUPerc"].rstrip("%")), found.get(service, (0.0, 0.0))
            found[service] = (before[0] + load, before[1] + memory)  # all copies together
    return found


def queue_lengths(env: Mapping[str, str]) -> dict[str, int]:
    request = urllib.request.Request(f"http://127.0.0.1:{env['RABBITMQ_UI_PORT']}/api/queues/%2F")
    login = f"{env['RABBITMQ_USER']}:{env['RABBITMQ_PASSWORD']}".encode()
    request.add_header("Authorization", f"Basic {base64.b64encode(login).decode()}")
    with urllib.request.urlopen(request, timeout=10) as response:
        rows: list[dict[str, Any]] = json.load(response)
    lengths = {row["name"]: int(row.get("messages", 0)) for row in rows}
    return {name: lengths.get(name, 0) for name in QUEUES}


class Sampler:
    """`progress` gives the simulator's own numbers: messages and files sent so far, and so on."""

    def __init__(
        self,
        env: Mapping[str, str],
        connection: psycopg.Connection[dict[str, Any]],
        progress: Callable[[], Mapping[str, float]],
    ) -> None:
        self._env, self._connection, self._progress = env, connection, progress
        self.rows: list[dict[str, float]] = []

    async def run(self) -> None:
        start = time.time()
        while True:
            began = time.monotonic()
            loads, lengths, arrived = await asyncio.gather(
                container_loads(),
                asyncio.to_thread(queue_lengths, self._env),
                asyncio.to_thread(self._arrived, start),
            )
            row: dict[str, float] = {"seconds": round(time.time() - start, 1), **self._progress()}
            row["files_waiting_in_inboxes"] = max(0, row.pop("uploads") - arrived)
            row |= lengths
            # Everything on this computer. Much more than all containers: something else is busy.
            row["computer_percent"] = psutil.cpu_percent()
            for service, (load, memory) in sorted(loads.items()):
                row[f"{service}_cpu_percent"] = round(load, 1)
                row[f"{service}_memory_mb"] = round(memory, 1)
            self.rows.append(row)
            await asyncio.sleep(max(0.0, EVERY - (time.monotonic() - began)))

    def _arrived(self, start: float) -> int:
        query = ARRIVED.replace("%s", "to_timestamp(%s)")
        row = self._connection.execute(query, [start]).fetchone()
        assert row
        return int(row["files"])


def count_troubles(since: float) -> dict[str, dict[str, int]]:
    """Warnings and errors in the log of each service, by their text without the changing parts."""
    names = subprocess.run(
        ["docker", "ps", "--format", "{{.Names}}"], capture_output=True, text=True, check=True
    ).stdout.split()
    found: dict[str, dict[str, int]] = {}
    for name in names:
        match = CONTAINER.fullmatch(name)
        if not match or match[1] not in SERVICES:
            continue
        done = subprocess.run(
            ["docker", "logs", "--since", str(int(since)), name],
            capture_output=True,
            check=True,
        )
        lines = (done.stdout + done.stderr).decode("utf-8", "replace").splitlines()
        counts = Counter(_general(line) for line in lines if re.search(" (WARNING|ERROR) ", line))
        if counts:
            before = Counter(found.get(match[1], {}))
            found[match[1]] = dict((before + counts).most_common(10))
    return found


def _general(line: str) -> str:
    """The same text for the same trouble: no time, no id, no partner number."""
    text = re.split(r" (?=WARNING|ERROR)", line, maxsplit=1)[1]
    text = re.sub(r"[0-9a-f]{8}-[0-9a-f-]{27}", "<id>", text)
    return re.sub(r"(sim|partner)-\w+", "<partner>", text)[:160]


def write_csv(rows: list[dict[str, Any]], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    names = list(dict.fromkeys(name for row in rows for name in row))
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, names, restval="", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
