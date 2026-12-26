"""Does the hub find every error that the generator makes, and nothing else?

    make generator-check

    uv run python tools/generator/check.py --trades 3000 --report docs/results/generator.md

This runs the processor's own code on generated files, without a database or a network. A message
counts as right only if the errors found are exactly the expected one: a second error, or an
error in a neighbour message, makes it wrong.
"""

import argparse
import os
import platform
import sys
import time
from collections import Counter
from collections.abc import Iterable, Mapping
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from batches import File, Generator, Mix
from catalog import make_partners
from edi_core import (
    DEFAULT_RULES,
    Directory,
    Severity,
    load_directory,
    read_despatched_quantities,
    read_ordered_quantities,
)
from faults import FAULTS
from hub_processor.analysis import Finding, judge, read_file

ROOT = Path(__file__).resolve().parents[2]


@dataclass(slots=True)
class Tally:
    files: int = 0
    copies: int = 0
    bytes: int = 0
    longest: int = 0
    """Segments in the longest file."""
    good: Counter[str] = field(default_factory=Counter)
    """Messages without an error, by type."""
    good_accepted: Counter[str] = field(default_factory=Counter)
    made: Counter[str] = field(default_factory=Counter)
    """Errors by name."""
    caught: Counter[str] = field(default_factory=Counter)
    surprises: list[str] = field(default_factory=list)

    def add(self, other: "Tally") -> None:
        self.files += other.files
        self.copies += other.copies
        self.bytes += other.bytes
        self.longest = max(self.longest, other.longest)
        self.good += other.good
        self.good_accepted += other.good_accepted
        self.made += other.made
        self.caught += other.caught
        self.surprises += other.surprises


def check(files: Iterable[File], directory: Directory, now: datetime) -> Tally:
    """Judge the files in this order, and remember the orders like the database does."""
    tally, open_quantities = Tally(), dict[str, dict[str, Decimal]]()
    for file in files:
        tally.files += 1
        tally.bytes += len(file.data)
        if file.copy_of:
            tally.copies += 1  # found by its hash, before anybody reads it
            continue
        findings = _judge(file, directory, now, open_quantities)
        tally.longest = max(tally.longest, file.data.count(b"'"))
        if len(findings) != len(file.messages):
            tally.surprises.append(f"{file.name}: {len(findings)} messages found")
            continue
        for expected, finding in zip(file.messages, findings, strict=True):
            errors = {str(one.code) for one in finding.issues if one.severity is Severity.ERROR}
            right = errors == ({expected.code} if expected.code else set())
            right = right and finding.accepted == (not expected.code)
            if expected.fault:
                tally.made[expected.fault] += 1
                tally.caught[expected.fault] += right
            else:
                tally.good[expected.kind] += 1
                tally.good_accepted[expected.kind] += right
            if not right:
                tally.surprises.append(
                    f"{file.name}, {expected.kind} {expected.number}: expected"
                    f" {expected.code or 'no error'} ({expected.fault or 'good'}), found"
                    f" {sorted(errors) or 'none'}"
                )
    return tally


def _judge(
    file: File,
    directory: Directory,
    now: datetime,
    open_quantities: dict[str, dict[str, Decimal]],
) -> list[Finding]:
    known: Mapping[str, Mapping[str, Decimal]] = open_quantities
    content = read_file(file.data, directory)
    findings, _ = judge(content, directory, DEFAULT_RULES, now, known)
    ordered = read_ordered_quantities(content.sound, directory) if content.sound else {}
    for finding in findings:
        if finding.message is None or not finding.accepted:
            continue
        if finding.message_type == "ORDERS":
            open_quantities[finding.document_number] = ordered[finding.document_number]
        for order, items in read_despatched_quantities(finding.message, directory).items():
            for item, quantity in items.items():
                if order in open_quantities:
                    open_quantities[order][item] -= quantity
    return findings


def run_part(part: int, trades: int, partners: int, errors: float, now: datetime) -> Tally:
    mix = Mix(errors=errors, duplicates=0.05, large_orders=0.002, in_any_order=False)
    generator = Generator(make_partners(partners), f"chk{part:03d}", mix, now, seed=part)
    return check(generator.files(trades), load_directory(ROOT / "specs"), now)


def report(tally: Tally, seconds: float, partners: int, now: datetime) -> str:
    good, accepted = tally.good.total(), tally.good_accepted.total()
    made, caught = tally.made.total(), tally.caught.total()
    lines = [
        "# Generated messages against the validator",
        "",
        "Written by `make generator-check`. Every file comes from"
        " [tools/generator](../../tools/generator),",
        "which knows what is wrong with it. The hub's own code then has to find exactly that: one",
        "error too many counts as a miss, just like none. All names, GLNs and GTINs are invented.",
        "",
        f"Run on {now:%Y-%m-%d} with {partners} partners, in {seconds:.0f} seconds on"
        f" {os.cpu_count()} processor threads ({platform.system()}, Python"
        f" {platform.python_version()}).",
        "",
        "| What | Number |",
        "| --- | ---: |",
        f"| Files | {tally.files:,} ({tally.bytes / 1e6:.0f} MB) |",
        f"| of these, second copies | {tally.copies:,} |",
        f"| Segments in the longest file | {tally.longest:,} |",
        f"| Good messages | {good:,} |",
        f"| accepted | {accepted:,} (**{_share(accepted, good)}**) |",
        f"| Messages with an error | {made:,} |",
        f"| caught as the expected error, and no other | {caught:,} (**{_share(caught, made)}**) |",
        "",
        "## Good messages",
        "",
        "| Type | Made | Accepted |",
        "| --- | ---: | ---: |",
        *(f"| {k} | {tally.good[k]:,} | {tally.good_accepted[k]:,} |" for k in sorted(tally.good)),
        "",
        "## Expected against caught errors",
        "",
        "| Kind | Error | Expected code | Made | Caught |",
        "| --- | --- | --- | ---: | ---: |",
        *(
            f"| {fault.family} | {fault.name} | `{fault.code}` |"
            f" {tally.made[fault.name]:,} | {tally.caught[fault.name]:,} |"
            for fault in FAULTS
        ),
        "",
    ]
    return "\n".join(lines)


def _share(part: int, whole: int) -> str:
    """Never rounded up to 100%."""
    if not whole or part == whole:
        return "100%" if whole else "none made"
    return f"{min(part / whole * 100, 99.99):.2f}%"


def main() -> int:
    parser = argparse.ArgumentParser(description="Check the validator with generated messages.")
    parser.add_argument("--trades", type=int, default=3000)
    parser.add_argument("--partners", type=int, default=10)
    parser.add_argument("--errors", type=float, default=0.3, help="share of messages")
    parser.add_argument("--report", type=Path, help="write the result into this file")
    options = parser.parse_args()
    now, start = datetime.now(), time.perf_counter()
    parts = min(8, max(1, (os.cpu_count() or 2) // 2))
    total = Tally()
    with ProcessPoolExecutor(parts) as pool:
        jobs = [
            pool.submit(
                run_part, part, options.trades // parts, options.partners, options.errors, now
            )
            for part in range(parts)
        ]
        for job in jobs:
            total.add(job.result())
    text = report(total, time.perf_counter() - start, options.partners, now)
    if options.report:
        options.report.parent.mkdir(parents=True, exist_ok=True)
        options.report.write_bytes(text.encode())
    print(text)
    for surprise in total.surprises[:20]:
        print(surprise, file=sys.stderr)
    never = [fault.name for fault in FAULTS if not total.made[fault.name]]
    if never:
        print(f"never made: {', '.join(never)}", file=sys.stderr)
    return 1 if total.surprises or never else 0


if __name__ == "__main__":
    sys.exit(main())
