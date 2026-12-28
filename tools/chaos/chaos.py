"""Failure tests: break one thing at a time under steady traffic (`make chaos`).

    make chaos              all nine, about 50 minutes
    make chaos ONLY="3 4"   only these
    make chaos ONLY=report  only write docs/results/chaos.md again

Each one is described, measured and counted in docs/results/chaos.md.
"""

import asyncio
import sys
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(TOOLS / name) for name in ("stack", "generator", "loadtest")]

import httpx  # noqa: E402

from experiments import EXPERIMENTS  # noqa: E402
from lab import Lab, Record  # noqa: E402
from report import write_report  # noqa: E402


async def main(wanted: set[int]) -> int:
    failed = []
    async with httpx.AsyncClient(timeout=30) as http:
        for one in EXPERIMENTS:
            if one.number not in wanted:
                continue
            print(f"\n{one.number}. {one.title}", flush=True)
            record = Record(one.number, one.title, one.expected, one.action)
            try:
                await Lab(record, one.rate, http).carry_out(one.run)
            except Exception as error:
                record.problems.append(f"the experiment itself stopped: {error!r}")
                record.save()
                print(f"  STOPPED: {error!r}")
            if record.problems:
                failed.append(one.number)
    write_report()
    print(f"\nwith problems: {failed}" if failed else "\nall as expected")
    return 1 if failed else 0


if __name__ == "__main__":
    if sys.argv[1:] == ["report"]:
        write_report()
        sys.exit(0)
    numbers = {int(one) for one in sys.argv[1:]} or {one.number for one in EXPERIMENTS}
    sys.exit(asyncio.run(main(numbers)))
