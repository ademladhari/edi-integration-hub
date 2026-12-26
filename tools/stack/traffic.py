"""Everyday traffic from both partners, so there is something to see (`make demo-traffic`).

    uv run python tools/stack/traffic.py --minutes 2
    uv run python tools/stack/traffic.py --minutes 20 --broken 0.5

Every trade is an order, and a little later its despatch advice and its invoice. Some files are
broken and some come twice. The partners confirm our order responses. Meanwhile the pretend ERP
fails now and then, and refuses one order for good, so there is one message to resend at the end.
"""

import argparse
import asyncio
import json
import random
import re
import sys
import time
import urllib.request
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime

from confirm import confirm
from edi_core import load_directory
from keys import ROOT, read_env
from send import log_in, upload, with_new_reference

SAMPLES = ROOT / "tests" / "samples"
FOLDERS = {
    "partner-a": SAMPLES / "valid" / "messages",
    "partner-b": SAMPLES / "partners" / "partner-b",
}
NUMBER = re.compile(rb"\b(PO-2026-1001|NH-88120|DA-2027-0042|RE-2027-0815)\b")
LATER = 5  # trades between an order and its despatch advice and invoice
DUPLICATES = 0.03


@dataclass(frozen=True, slots=True)
class File:
    partner: str
    name: str
    data: bytes


class Traffic:
    def __init__(self, run: str, broken: float, seed: int = 1) -> None:
        self._run, self._broken = run, broken
        self._dice = random.Random(seed)
        self._files = 0

    def trade(self, number: int) -> Iterator[File]:
        """The files that are sent in one go: a new order, and what belongs to an older one."""
        yield from self._send("orders", number)
        if number >= LATER:
            yield from self._send("desadv", number - LATER)
            yield from self._send("invoic", number - LATER)

    def _send(self, kind: str, trade: int) -> Iterator[File]:
        # Always the same partner for a trade. Partner A sends more.
        partner = "partner-b" if trade % 3 == 2 else "partner-a"
        data = (FOLDERS[partner] / f"{kind}.edi").read_bytes()
        data = NUMBER.sub(rb"\g<1>-" + f"{self._run}-{trade}".encode(), data)
        data = with_new_reference(data, f"{self._run}{self._files:05d}")
        if self._dice.random() < self._broken:
            data = re.sub(rb"UNT\+\d+", b"UNT+99", data)  # a wrong number of segments
        for copy in range(2 if self._dice.random() < DUPLICATES else 1):
            yield File(partner, f"demo-{self._run}-{self._files:05d}-{copy}.edi", data)
        self._files += 1


def switch_erp(port: str, changes: dict[str, object]) -> dict[str, object]:
    """Change the pretend ERP's switches. Returns how they were."""
    url = f"http://127.0.0.1:{port}/admin/switches"
    with urllib.request.urlopen(url, timeout=10) as response:
        before: dict[str, object] = json.load(response)
    request = urllib.request.Request(
        url, json.dumps(changes).encode(), {"Content-Type": "application/json"}, method="PATCH"
    )
    urllib.request.urlopen(request, timeout=10).close()
    return before


async def run(minutes: float, rate: float, broken: float, calm: bool) -> None:
    env = read_env(ROOT / ".env")
    name = f"{datetime.now():%d%H%M%S}"
    traffic = Traffic(name, broken)
    before: dict[str, object] | None = None
    if not calm:
        refused = f"PO-2026-1001-{name}-1"
        before = switch_erp(env["ERP_PORT"], {"failure_rate": 0.1, "refuse_numbers": [refused]})
    port, sent, trade = int(env["SFTP_PORT"]), 0, 0
    directory = load_directory(ROOT / "specs")
    start = time.monotonic()
    try:
        async with log_in("partner-a", port) as a, log_in("partner-b", port) as b:
            accounts = {"partner-a": a, "partner-b": b}
            print(
                f"sending for {minutes:g} minutes, watch it at http://localhost:{env['GRAFANA_PORT']}"
            )
            while time.monotonic() - start < minutes * 60:
                for file in traffic.trade(trade):
                    await upload(accounts[file.partner], file.name, file.data)
                    sent += 1
                trade += 1
                for account in accounts.values():
                    await confirm(account, directory)
                await asyncio.sleep(max(0, start + trade / rate - time.monotonic()))
            await asyncio.sleep(10)  # the last messages should still meet the unreliable ERP
            for account in accounts.values():
                await confirm(account, directory)
    finally:
        if before is not None:
            switch_erp(env["ERP_PORT"], before)
    print(f"sent {sent} files")
    if before is not None:
        print(f"one order was refused and is dead: http://localhost:{env['API_PORT']}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Send everyday traffic to the hub.")
    parser.add_argument("--minutes", type=float, default=2)
    parser.add_argument("--rate", type=float, default=0.5, help="trades per second, 3 files each")
    parser.add_argument("--broken", type=float, default=0.05, help="share of files with an error")
    parser.add_argument("--calm", action="store_true", help="leave the ERP's switches alone")
    options = parser.parse_args()
    asyncio.run(run(options.minutes, options.rate, options.broken, options.calm))
    return 0


if __name__ == "__main__":
    sys.exit(main())
