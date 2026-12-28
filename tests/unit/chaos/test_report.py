"""The report of the failure tests: complete, and honest about what went wrong."""

import re
from pathlib import Path

import yaml

from experiments import EXPERIMENTS, SMALL_ARCHIVE
from keys import ROOT
from lab import Record
from report import anchor, clock, duration, recovery, write_report


def record(number: int, **changes: object) -> Record:
    made = Record(number, "The ERP is down, twice", "All goes well.", "Stop it.")
    made.started = "2026-12-26 10:00"
    made.diary = [(0.0, "steady traffic"), (75.4, "the ERP is stopped")]
    made.recovery_seconds, made.count = 131.0, ["10 files sent", "nothing lost"]
    made.screenshot = f"{number}-overview.png"
    for name, value in changes.items():
        setattr(made, name, value)
    return made


def test_one_section_per_experiment_in_order(tmp_path: Path) -> None:
    for number in (10, 2):
        record(number).save(tmp_path / "chaos")
    (tmp_path / "chaos" / "2.md").write_text("**Runbook:** the page was wrong.\n", "utf-8")
    write_report(tmp_path)
    text = (tmp_path / "chaos.md").read_text("utf-8")
    assert re.findall("^## (.+)$", text, re.M) == [
        "2. The ERP is down, twice",
        "10. The ERP is down, twice",
    ]
    link = "[The ERP is down, twice](#2-the-erp-is-down-twice)"
    assert f"| 2 | {link} | 2 min 11 s | nothing |" in text
    assert "| 1:15 | the ERP is stopped |" in text
    assert text.count("**Runbook:** the page was wrong.") == 1
    assert "![Grafana during experiment 10](chaos/10-overview.png)" in text
    assert "Problems" not in text


def test_problems_are_not_hidden(tmp_path: Path) -> None:
    record(3, problems=["a.edi: lost"], recovery_seconds=None).save(tmp_path / "chaos")
    write_report(tmp_path)
    text = (tmp_path / "chaos.md").read_text("utf-8")
    assert "| not reached | **1 problems** |" in text
    assert "**Problems:**\n\n- a.edi: lost" in text


def test_times() -> None:
    assert [clock(one) for one in (0, 9.9, 60, 605)] == ["0:00", "0:09", "1:00", "10:05"]
    assert [duration(one) for one in (4.4, 100, 131)] == ["4 s", "1 min 40 s", "2 min 11 s"]
    assert [recovery(one) for one in (0, 40, None)] == ["under 15 s", "40 s", "not reached"]
    assert anchor({"number": 9, "title": "The SFTP server"}) == "9-the-sftp-server"


def test_the_nine_experiments_of_the_plan() -> None:
    assert [one.number for one in EXPERIMENTS] == list(range(1, 10))


def test_the_small_disk_replaces_the_archive_everywhere() -> None:
    """A service that still used the big one would look for files that aren't there."""
    compose = yaml.safe_load((ROOT / "ops" / "docker-compose.yml").read_text("utf-8"))
    using = {
        name
        for name, service in compose["services"].items()
        if any(str(one).startswith("archive:") for one in service.get("volumes", []))
    }
    assert set(yaml.safe_load(SMALL_ARCHIVE)["services"]) >= using
    assert "intake" in using
