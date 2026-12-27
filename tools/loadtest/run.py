"""The load test (`make loadtest`): 5 minutes to warm up, an hour at 100,000 messages an hour, and
10 minutes at three times that rate. Then every message is accounted for.

    make loadtest NAME=before
    uv run python tools/loadtest/run.py trial --minutes 0.5 2 1

On a computer that gets too hot, do it in two parts, with a break between them. The second part goes
on with the database that the first one filled:

    uv run python tools/loadtest/run.py after --minutes 5 60 0
    uv run python tools/loadtest/run.py after-burst --minutes 0 0 10

To end a run early and keep what it has measured, create the file build/loadtest/stop.

Needs ten test partners: make sim-partners COUNT=10, then make up. The numbers go to
docs/results/load-test/NAME, the list of all messages to build/loadtest.
"""

import argparse
import asyncio
import json
import platform
import subprocess
import sys
import time
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

TOOLS = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(TOOLS / "stack"), str(TOOLS / "generator")]

from batches import Generator, Mix, new_run  # noqa: E402
from catalog import make_partners  # noqa: E402
from edi_core import load_directory  # noqa: E402
from keys import ROOT, read_env  # noqa: E402
from measure import (  # noqa: E402
    by_minute,
    by_phase,
    clock_difference,
    container_table,
    read_journeys,
)
from sampler import Sampler, count_troubles, write_csv  # noqa: E402
from screenshots import take  # noqa: E402
from simulate import ENDLESS, settle, show  # noqa: E402
from simulator import Pace, Phase, Simulator, write_list  # noqa: E402
from verify import database, verify  # noqa: E402

PARTNERS = 10
STEADY = 100_000 / 3600  # messages per second
BURST = 3 * STEADY
MIX = Mix(errors=0.02, duplicates=0.01, large_orders=0.0002)


async def run(name: str, minutes: list[float]) -> int:
    env, now = read_env(ROOT / ".env"), datetime.now()
    accounts = [one for one in env["SFTP_PARTNERS"].split() if one.startswith("sim-")]
    if len(accounts) != PARTNERS:
        print(f"make sim-partners COUNT={PARTNERS}, then make up", file=sys.stderr)
        return 2
    rates = (STEADY, STEADY, BURST)
    names = ("warm-up", "steady", "burst")
    phases = [Phase(n, m * 60, r) for n, m, r in zip(names, minutes, rates, strict=True) if m]
    run_name = new_run(now)
    generator = Generator(make_partners(PARTNERS), run_name, MIX, now)
    simulator = Simulator(accounts, int(env["SFTP_PORT"]), load_directory(ROOT / "specs"))
    folder = ROOT / "docs" / "results" / "load-test" / name
    print(f"run {run_name}: {sum(minutes):g} minutes, results in {folder}", flush=True)

    def progress() -> dict[str, float]:
        files = len(simulator.sent)
        return {
            "messages_sent": simulator.messages_sent,
            "uploads": files + simulator.confirmed,
            "sender_late_seconds": round(simulator.behind, 1),
        }

    with database(env) as connection:
        ahead, sampler = clock_difference(connection), Sampler(env, connection, progress)
        start = time.time()
        sampling = asyncio.create_task(sampler.run())
        kept = ROOT / "build" / "loadtest"
        stopping = asyncio.create_task(asked_to_stop(kept / "stop"))
        try:
            async with simulator.running():
                sending = asyncio.create_task(
                    simulator.send(generator.files(ENDLESS), Pace(phases))
                )
                await first_of(sending, stopping)
                sent_after = time.time() - start
                settling = asyncio.create_task(settle(env, simulator, 1800))
                await first_of(settling, stopping)
                settled = settling.result()
        finally:  # so that an interrupted run can still be looked into
            sampling.cancel()
            stopping.cancel()
            write_list(simulator.sent, kept / f"{name}-{run_name}.jsonl")
            write_csv(sampler.rows, kept / f"{name}-{run_name}.csv")
        finished_after = time.time() - start
        result = verify(env, run_name, [one.file for one in simulator.sent], simulator.answers)
        journeys = read_journeys(connection, run_name, simulator.sent, start, ahead)
    write_csv(sampler.rows, folder / "samples.csv")
    write_csv(by_minute(journeys), folder / "minutes.csv")
    summary = {
        "run": run_name,
        "started": f"{now:%Y-%m-%d %H:%M}",
        "computer": computer(),
        "phases": by_phase(journeys, phases),
        "seconds_after_the_last_upload": round(finished_after - sent_after, 1),
        "longest_queues": longest_queues(sampler.rows),
        "sender_late_at_most_seconds": max(row["sender_late_seconds"] for row in sampler.rows),
        "computer_percent_on_average": round(
            sum(row["computer_percent"] for row in sampler.rows) / len(sampler.rows), 1
        ),
        "containers": containers(sampler.rows, phases),
        "warnings_and_errors": count_troubles(start),
        "settled": settled,
        "count": show(result).splitlines(),
        "problems": result.problems[:200],
    }
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "summary.json").write_bytes((json.dumps(summary, indent=2) + "\n").encode())
    await take(env, folder, start - 30, start + finished_after + 30)
    print(json.dumps({k: v for k, v in summary.items() if k != "containers"}, indent=1))
    return 0 if settled and result.fine else 1


async def asked_to_stop(file: Path) -> None:
    file.unlink(missing_ok=True)
    while not file.exists():
        await asyncio.sleep(2)


async def first_of(work: "asyncio.Task[Any]", stopping: "asyncio.Task[None]") -> None:
    """Wait for the work, but not if somebody asks to stop."""
    await asyncio.wait({work, stopping}, return_when=asyncio.FIRST_COMPLETED)
    if not work.done():
        work.cancel()
        raise SystemExit("stopped early: the list and the samples are in build/loadtest")
    work.result()


def computer() -> dict[str, str | float]:
    info = ["docker", "info", "--format", "{{.NCPU}} {{.MemTotal}}"]
    cores, memory = subprocess.run(info, capture_output=True, text=True, check=True).stdout.split()
    return {
        "processor": platform.processor(),
        "threads_for_docker": int(cores),
        "memory_for_docker_gb": round(int(memory) / 1e9, 1),
        "system": platform.platform(),
    }


def longest_queues(rows: list[dict[str, float]]) -> dict[str, float]:
    names = ("files_waiting_in_inboxes", "edi.received", "edi.mapped", "edi.dead", "edi.poison")
    return {name: max(row[name] for row in rows) for name in names}


def containers(
    rows: list[dict[str, float]], phases: list[Phase]
) -> Mapping[str, list[dict[str, float | str]]]:
    found, start = {}, 0.0
    for phase in phases:
        if any(start <= row["seconds"] < start + phase.seconds for row in rows):
            found[phase.name] = container_table(list(rows), start, start + phase.seconds)
        start += phase.seconds
    return found


def main() -> int:
    parser = argparse.ArgumentParser(description="Measure the hub under load.")
    parser.add_argument("name", help="for the folder of the results, such as before or after")
    parser.add_argument(
        "--minutes",
        type=float,
        nargs=3,
        default=(5, 60, 10),
        metavar=("WARM-UP", "STEADY", "BURST"),
    )
    options = parser.parse_args()
    return asyncio.run(run(options.name, list(options.minutes)))


if __name__ == "__main__":
    sys.exit(main())
