"""The final count. It has to notice every way in which a message can be lost or doubled."""

import asyncio
from collections.abc import Callable
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Any

import asyncssh
import pytest

import simulator
from batches import File, Generator, Mix
from catalog import make_partners
from simulator import Pace, Phase, Simulator
from verify import ERP_TYPES, compare


def sent() -> list[File]:
    mix = Mix(errors=0.3, duplicates=0.3)
    return list(Generator(make_partners(3), "v1", mix, datetime(2026, 12, 26)).files(40))


class Hub:
    """What a perfect hub and ERP know after these files."""

    def __init__(self, files: list[File]) -> None:
        self.rows: list[dict[str, Any]] = []
        self.erp: list[dict[str, Any]] = []
        self.responses: list[dict[str, Any]] = []
        self.answers: dict[tuple[str, str], int] = {}
        for file in files:
            base = {"partner": file.partner, "name": file.name, "reference": file.reference}
            if file.copy_of:
                self.rows.append(
                    {**base, "copy": True, "status": "DUPLICATE", "number": "", "codes": []}
                )
                continue
            self.answers[file.partner, file.reference] = 1
            for one in file.messages:
                good = not one.code
                self.rows.append(
                    {
                        **base,
                        "copy": False,
                        "status": "DELIVERED" if good else "REJECTED",
                        "number": one.number,
                        "codes": [one.code] if one.code else [],
                    }
                )
                if good:
                    self.erp.append(
                        {"type": ERP_TYPES[one.kind], "number": one.number, "copies": 1}
                    )
                if good and one.kind == "ORDERS":
                    self.responses.append({"number": one.number, "status": "ACKNOWLEDGED"})


def test_a_perfect_run() -> None:
    files = sent()
    hub = Hub(files)
    result = compare(files, hub.rows, hub.erp, hub.responses, hub.answers)
    assert result.problems == []
    assert result.fine
    assert result.files == len(files)
    assert result.copies == sum(bool(file.copy_of) for file in files) > 0
    assert result.in_erp == result.accepted > 0
    assert result.rejected > 0
    assert result.responses == result.confirmed > 0
    assert result.answers == result.files - result.copies


def lose_a_file(hub: Hub) -> None:
    name = hub.rows[0]["name"]
    hub.rows = [row for row in hub.rows if row["name"] != name]


def lose_a_message(hub: Hub) -> None:
    del hub.rows[0]


def process_a_copy(hub: Hub) -> None:
    copy = next(row for row in hub.rows if row["copy"])
    same = [row for row in hub.rows if row["reference"] == copy["reference"] and not row["copy"]]
    hub.rows.remove(copy)
    hub.rows += [{**row, "name": copy["name"]} for row in same]


def leave_one_undelivered(hub: Hub) -> None:
    next(row for row in hub.rows if row["status"] == "DELIVERED")["status"] = "DEAD"


def find_another_error(hub: Hub) -> None:
    next(row for row in hub.rows if row["codes"])["codes"] = ["TOO_LONG", "TOO_SHORT"]


def lose_one_in_the_erp(hub: Hub) -> None:
    hub.erp.pop()


def deliver_twice(hub: Hub) -> None:
    hub.erp[0]["copies"] = 2


def deliver_a_rejected_one(hub: Hub) -> None:
    hub.erp.append({"type": "order", "number": "PO-v1-999999", "copies": 1})


def forget_an_order_response(hub: Hub) -> None:
    hub.responses.pop()


def answer_an_order_twice(hub: Hub) -> None:
    hub.responses.append(hub.responses[0])


def forget_a_contrl(hub: Hub) -> None:
    hub.answers.popitem()


def send_a_contrl_twice(hub: Hub) -> None:
    hub.answers[next(iter(hub.answers))] = 2


def invent_a_file(hub: Hub) -> None:
    hub.rows.append({**hub.rows[0], "reference": "v1-other", "name": "other.edi"})


@pytest.mark.parametrize(
    "damage",
    [
        lose_a_file,
        lose_a_message,
        process_a_copy,
        leave_one_undelivered,
        find_another_error,
        lose_one_in_the_erp,
        deliver_twice,
        deliver_a_rejected_one,
        forget_an_order_response,
        answer_an_order_twice,
        forget_a_contrl,
        send_a_contrl_twice,
        invent_a_file,
    ],
    ids=lambda damage: damage.__name__,
)
def test_every_kind_of_damage_is_noticed(damage: Callable[[Hub], None]) -> None:
    files = sent()
    hub = Hub(files)
    damage(hub)
    assert not compare(files, hub.rows, hub.erp, hub.responses, hub.answers).fine


# --- The partners ---------------------------------------------------------------------------


def test_the_pace_changes_with_the_phases() -> None:
    pace = Pace([Phase("warm-up", 10, 1), Phase("steady", 10, 5)])
    assert pace.due(0) == 0
    assert pace.due(9) == 9
    assert pace.due(10) == 10
    assert pace.due(35) == 15
    assert pace.due(59) == pytest.approx(19.8)
    assert pace.due(60) is None


@pytest.mark.parametrize("arrived", [True, False])
async def test_a_broken_connection_neither_loses_nor_doubles_a_file(
    monkeypatch: pytest.MonkeyPatch, arrived: bool
) -> None:
    """The first upload breaks off. Either the file is there already, or it isn't."""
    server: list[str] = []
    breaks = iter([True])

    class Sftp:
        async def exists(self, path: str) -> bool:
            return False

        async def listdir(self, path: str) -> list[str]:
            moved = [name.replace(".edi", ".1234abcd.edi") for name in server]
            return moved if path == "/inbox/processed" else []

    @asynccontextmanager
    async def log_in(partner: str, port: int):  # type: ignore[no-untyped-def]
        yield Sftp()

    async def upload(sftp: Sftp, name: str, data: bytes) -> None:
        if next(breaks, False):
            if arrived:
                server.append(name)
            raise asyncssh.ConnectionLost("gone")
        server.append(name)

    monkeypatch.setattr(simulator, "log_in", log_in)
    monkeypatch.setattr(simulator, "upload", upload)
    monkeypatch.setattr(simulator, "AGAIN", 0.0)
    files = [file for file in sent() if not file.copy_of][:20]
    partners = Simulator(sorted({file.partner for file in files}), 0, None)  # type: ignore[arg-type]
    async with asyncio.timeout(10), partners.running():
        await partners.send(files, Pace([Phase("all", 1, 100_000)]))
    assert sorted(server) == sorted(file.name for file in files)
    assert len(partners.sent) == len(files)
