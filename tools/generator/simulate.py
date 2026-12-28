"""Test partners trade with the running hub, and at the end every single message is accounted for.

    uv run python tools/generator/simulate.py --minutes 1 --rate 5 --errors 0.1

Needs test partners: make sim-partners COUNT=10, then make up.
"""

import argparse
import asyncio
import sys
import time
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "stack"))

from batches import Generator, Mix, new_run
from catalog import make_partners
from edi_core import load_directory
from keys import ROOT, read_env
from simulator import Pace, Phase, Simulator
from verify import Result, database, unfinished, verify

ENDLESS = 10_000_000  # trades; the pace decides when it is over


async def settle(env: Mapping[str, str], simulator: Simulator, longest: float) -> bool:
    """Wait until nothing is on its way and the last answers have arrived. False: gave up."""
    end, quiet, before = time.monotonic() + longest, 0, (-1, -1)
    with database(env) as connection:
        while time.monotonic() < end:
            left = await asyncio.to_thread(unfinished, connection)
            now = (simulator.answers.total(), simulator.confirmed)
            quiet = quiet + 1 if left == 0 and now == before else 0
            if quiet == 4:  # longer than intake and outbound need to look again
                return True
            before = now
            await asyncio.sleep(1.5)
    return False


def show(result: Result) -> str:
    lines = [
        f"{result.files} files sent, {result.copies} of them second copies",
        f"{result.accepted} good messages, {result.in_erp} documents in the ERP",
        f"{result.rejected} messages with an error",
        f"{result.responses} order responses, {result.confirmed} confirmed",
        f"{result.answers} CONTRL answers",
        *result.problems[:30],
        "nothing lost, nothing twice, everything as expected"
        if result.fine
        else f"{len(result.problems)} PROBLEMS",
    ]
    return "\n".join(lines)


async def run(options: argparse.Namespace) -> int:
    env, now = read_env(ROOT / ".env"), datetime.now()
    accounts = [name for name in env["SFTP_PARTNERS"].split() if name.startswith("sim-")]
    if not accounts:
        print("no test partners: make sim-partners COUNT=10, then make up", file=sys.stderr)
        return 2
    name = new_run(now)
    mix = Mix(errors=options.errors, duplicates=options.duplicates, large_orders=0.001)
    generator = Generator(make_partners(len(accounts)), name, mix, now, seed=options.seed)
    simulator = Simulator(accounts, int(env["SFTP_PORT"]), load_directory(ROOT / "specs"))
    pace = Pace([Phase("steady", options.minutes * 60, options.rate)])
    print(f"run {name}: {len(accounts)} partners, {options.rate:g} messages a second", flush=True)
    async with simulator.running():
        await simulator.send(generator.files(ENDLESS), pace)
        settled = await settle(env, simulator, 300)
    if not settled:
        print("after five minutes, there are still messages on their way", file=sys.stderr)
    result = verify(env, name, [one.file for one in simulator.sent], simulator.answers)
    print(show(result))
    return 0 if settled and result.fine else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Let test partners trade with the hub.")
    parser.add_argument("--minutes", type=float, default=1)
    parser.add_argument("--rate", type=float, default=5, help="messages per second")
    parser.add_argument("--errors", type=float, default=0.1, help="share of messages")
    parser.add_argument("--duplicates", type=float, default=0.05, help="share of files")
    parser.add_argument("--seed", type=int, default=1)
    return asyncio.run(run(parser.parse_args()))


if __name__ == "__main__":
    sys.exit(main())
