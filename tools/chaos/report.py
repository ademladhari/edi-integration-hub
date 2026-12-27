"""Writes docs/results/chaos.md from the results of the single experiments.

What a person observed and changed is in docs/results/chaos/<number>.md, and is put in as it is.
"""

import json
from pathlib import Path
from typing import Any

from keys import ROOT

RESULTS = ROOT / "docs" / "results"
HEAD = """\
# Failure tests

Written by `make chaos`. Each experiment breaks one thing while partners A and B trade with the
hub, and repairs it the way the [runbook](../runbook/README.md) says. At the end, every message that
was sent is looked up in the database and in the ERP.

*Recovery* is the time from the end of the fault until nothing older than 15 seconds was waiting,
including what the operator does.

In the screenshots, *95% were delivered within* looks back 15 minutes, and *Rejected* an hour. The
experiments follow each other, so these figures still contain the one before. That is why the first
is red for so long after experiment 1.
"""


def write_report(results: Path = RESULTS) -> None:
    records = [
        json.loads(path.read_text("utf-8"))
        for path in sorted((results / "chaos").glob("*.json"), key=lambda path: int(path.stem))
    ]
    table = ["| | Experiment | Recovery | Lost or doubled |", "| --- | --- | ---: | --- |"]
    for one in records:
        result = "nothing" if not one["problems"] else f"**{len(one['problems'])} problems**"
        table.append(
            f"| {one['number']} | [{one['title']}](#{anchor(one)}) |"
            f" {recovery(one['recovery_seconds'])} | {result} |"
        )
    sections = [_section(one, results / "chaos") for one in records]
    text = "\n".join([HEAD, *table, "", *sections])
    (results / "chaos.md").write_bytes((text.rstrip() + "\n").encode())


def _section(one: dict[str, Any], folder: Path) -> str:
    remarks = folder / f"{one['number']}.md"
    parts = [
        f"## {one['number']}. {one['title']}",
        f"**Expected:** {one['expected']}",
        f"**Done:** {one['action']} Run on {one['started']}.",
        "| Time | What happened |\n| ---: | --- |\n"
        + "\n".join(f"| {clock(at)} | {text} |" for at, text in one["diary"]),
        f"**Recovery:** {recovery(one['recovery_seconds'])}.",
        "**Count:**\n\n" + "\n".join(f"- {line}" for line in one["count"]),
    ]
    if one["problems"]:
        parts.append("**Problems:**\n\n" + "\n".join(f"- {line}" for line in one["problems"]))
    if remarks.exists():
        parts.append(remarks.read_text("utf-8").strip())
    if one["screenshot"]:
        parts.append(f"![Grafana during experiment {one['number']}](chaos/{one['screenshot']})")
    return "\n\n".join(parts) + "\n"


def anchor(one: dict[str, Any]) -> str:
    """The address that GitHub gives to the heading."""
    text = f"{one['number']}. {one['title']}".lower()
    return "".join(c for c in text if c.isalnum() or c in " -").replace(" ", "-")


def clock(seconds: float) -> str:
    return f"{int(seconds) // 60}:{int(seconds) % 60:02d}"


def recovery(seconds: float | None) -> str:
    return "under 15 s" if seconds is not None and seconds < 1 else duration(seconds)


def duration(seconds: float | None) -> str:
    if seconds is None:
        return "not reached"
    if seconds < 100:
        return f"{seconds:.0f} s"
    return f"{int(seconds) // 60} min {int(seconds) % 60} s"
