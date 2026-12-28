"""Intake on a real database, broker and SFTP connection, and what a crash leaves behind."""

import hashlib
import os
from pathlib import Path
from uuid import uuid4

import pytest
from aio_pika.abc import AbstractChannel
from prometheus_client import REGISTRY
from sqlalchemy import func, select

from hub_common import queues
from hub_common.archive import Archive
from hub_common.db import Sessions
from hub_common.models import Interchange, Message, Partner
from hub_common.partners import PartnerFolder
from hub_common.settings import HubSettings
from hub_common.sftp import PartnerFiles, open_account
from hub_intake.service import Intake, report_disk, report_partners
from tests.integration.conftest import Crash, SftpServer, crash_instead, drain

ORDER = Path(__file__).parents[1] / "samples" / "valid" / "messages" / "orders.edi"


class Setup:
    """One new partner, with an empty inbox and an intake service that looks into it."""

    def __init__(
        self,
        partner: str,
        folder: Path,
        intake: Intake,
        sessions: Sessions,
        channel: AbstractChannel,
    ) -> None:
        self.partner, self.folder, self.intake = partner, folder, intake
        self.sessions, self.channel = sessions, channel

    def upload(self, name: str, data: bytes, modified: int = 1_800_000_000) -> None:
        path = self.folder / "inbox" / name
        path.write_bytes(data)
        os.utime(path, (modified, modified))

    async def poll(self) -> bool:
        return await self.intake.poll([self.partner])

    async def statuses(self) -> dict[str, int]:
        query = (
            select(Message.status, func.count().label("count"))
            .where(Message.partner_id == self.partner)
            .group_by(Message.status)
        )
        async with self.sessions() as session:
            return {row.status: row[1] for row in await session.execute(query)}

    async def interchanges(self) -> list[Interchange]:
        query = select(Interchange).where(Interchange.partner_id == self.partner)
        async with self.sessions() as session:
            return list(await session.scalars(query.order_by(Interchange.received_at)))

    async def queued(self) -> list[str]:
        return [body["interchange_id"] for body in await drain(self.channel, queues.RECEIVED)]

    def left_in_inbox(self) -> list[str]:
        return sorted(p.name for p in (self.folder / "inbox").iterdir() if p.is_file())

    def processed(self) -> list[Path]:
        return sorted((self.folder / "inbox" / "processed").iterdir())


@pytest.fixture
async def setup(
    settings: HubSettings, sessions: Sessions, channel: AbstractChannel, sftp_server: SftpServer
) -> Setup:
    partner = f"partner-{uuid4().hex[:8]}"
    async with sessions.begin() as session:
        session.add(Partner(id=partner, name="Test"))
    intake = Intake(
        sessions,
        channel,
        Archive(settings.archive),
        lambda name: open_account(sftp_server.settings, name),
        max_file_bytes=100_000,
    )
    return Setup(partner, sftp_server.add_account(partner), intake, sessions, channel)


def order(number: int) -> bytes:
    return ORDER.read_bytes().replace(b"ORD0001", b"ORD%04d" % number)


async def test_fifty_files_become_fifty_received_messages(
    setup: Setup, settings: HubSettings
) -> None:
    for number in range(50):
        setup.upload(f"order-{number}.edi", order(number))
    assert await setup.poll()
    assert await setup.statuses() == {"RECEIVED": 50}
    files = await setup.interchanges()
    assert sorted(await setup.queued()) == sorted(str(file.id) for file in files)
    assert setup.left_in_inbox() == []
    assert len(setup.processed()) == 50
    for file in files:
        data = Archive(settings.archive).read(file.archive_path)
        assert hashlib.sha256(data).hexdigest() == file.sha256
        assert file.control_reference in data.decode("latin-1")
        assert file.collected_at is not None


@pytest.mark.parametrize("name", ["order.edi", "again.edi"], ids=["same-name", "other-name"])
async def test_the_same_file_twice_gives_one_duplicate(setup: Setup, name: str) -> None:
    setup.upload("order.edi", order(1))
    await setup.poll()
    setup.upload(name, order(1), modified=1_800_000_060)
    await setup.poll()
    assert await setup.statuses() == {"RECEIVED": 1, "DUPLICATE": 1}
    first, second = await setup.interchanges()
    assert second.duplicate_of == first.id
    assert await setup.queued() == [str(first.id)]
    assert len(setup.processed()) == 2


async def test_a_second_upload_with_the_same_file_time_is_still_a_duplicate(setup: Setup) -> None:
    """Some SFTP programs keep the time of the original file."""
    for _ in range(2):
        setup.upload("order.edi", order(1))
        await setup.poll()
    assert await setup.statuses() == {"RECEIVED": 1, "DUPLICATE": 1}


async def test_two_copies_in_one_go_give_one_duplicate(setup: Setup) -> None:
    setup.upload("a.edi", order(1))
    setup.upload("b.edi", order(1))
    await setup.poll()
    assert await setup.statuses() == {"RECEIVED": 1, "DUPLICATE": 1}


async def test_only_finished_files_are_taken(setup: Setup) -> None:
    setup.upload("half.edi.tmp", b"UNB+UN")
    setup.upload("notes.txt", b"hello")
    (setup.folder / "inbox" / "folder.edi").mkdir()
    setup.upload("BIG.EDI", b"x" * 100_001)
    setup.upload("UPPER.EDI", order(1))
    await setup.poll()
    assert await setup.statuses() == {"RECEIVED": 1}
    assert setup.left_in_inbox() == ["BIG.EDI", "half.edi.tmp", "notes.txt"]


async def test_unreadable_files_are_taken_as_well(setup: Setup) -> None:
    """The processor has to say what is wrong with them."""
    setup.upload("empty.edi", b"")
    setup.upload("noise.edi", bytes(range(256)))
    setup.upload("nul.edi", b"UNB+UNOC:3+A+B+261225:1200+R\x00F'")
    await setup.poll()
    assert await setup.statuses() == {"RECEIVED": 3}


@pytest.mark.skipif(os.name == "nt", reason="Windows can't store such a file name")
async def test_a_file_name_that_is_not_utf_8_is_taken_as_well(setup: Setup) -> None:
    setup.upload(os.fsdecode(b"odd-\xff.edi"), order(1))
    await setup.poll()
    assert await setup.statuses() == {"RECEIVED": 1}


async def test_one_unreachable_partner_does_not_stop_the_others(setup: Setup) -> None:
    setup.upload("order.edi", order(1))
    assert await setup.intake.poll(["partner-without-account", setup.partner])
    assert await setup.statuses() == {"RECEIVED": 1}
    assert not await setup.intake.poll(["partner-without-account"])
    assert (polls(setup.partner, "ok"), polls(setup.partner, "failed")) == (1, None)
    assert (polls("partner-without-account", "ok"), polls("partner-without-account", "failed")) == (
        None,
        2,
    )


def polls(partner: str, result: str) -> float | None:
    labels = {"partner": partner, "result": result}
    return REGISTRY.get_sample_value("hub_sftp_polls_total", labels)


def test_the_limit_for_silence_follows_the_partner_folders() -> None:
    def limits() -> dict[str, float]:
        found = [m for m in REGISTRY.collect() if m.name == "hub_partner_silence_limit_seconds"]
        return {sample.labels["partner"]: sample.value for sample in found[0].samples}

    def partner(name: str, active: bool, hours: float | None) -> PartnerFolder:
        return PartnerFolder(name, name, active, Path(), hours)

    folders = [partner("a", True, 24), partner("b", False, 24), partner("c", True, None)]
    report_partners(folders, {"broken": "partner.yaml: it must hold a name"})
    assert limits() == {"a": 86400}
    assert polls("broken", "failed") == 1
    report_partners([], {})
    assert limits() == {}


def test_the_space_for_the_archive_is_reported(tmp_path: Path) -> None:
    report_disk(Archive(tmp_path))
    size = REGISTRY.get_sample_value("hub_archive_disk_size_bytes")
    free = REGISTRY.get_sample_value("hub_archive_disk_free_bytes")
    assert size is not None
    assert free is not None
    assert 0 < free < size


# --- Crashes --------------------------------------------------------------------------------


@pytest.mark.parametrize("duplicate", [False, True], ids=["original", "duplicate"])
@pytest.mark.parametrize("after", [False, True], ids=["before", "after"])
@pytest.mark.parametrize("step", ["record", "publish", "move"])
async def test_a_crash_at_any_point_loses_nothing_and_doubles_nothing(
    setup: Setup, monkeypatch: pytest.MonkeyPatch, step: str, after: bool, duplicate: bool
) -> None:
    if duplicate:
        setup.upload("first.edi", order(1))
        await setup.poll()
    setup.upload("order.edi", order(1), modified=1_800_000_060)
    target, name = {
        "record": (Intake, "_record"),
        "publish": (queues, "publish"),
        "move": (PartnerFiles, "move_to_processed"),
    }[step]
    crash_instead(monkeypatch, target, name, after)
    if duplicate and step == "publish":
        await setup.poll()  # duplicates are never published, so there is nothing to crash
        monkeypatch.undo()
    else:
        with pytest.raises(Crash):
            await setup.poll()
    await setup.poll()
    await setup.poll()
    expected = {"RECEIVED": 1, "DUPLICATE": 1} if duplicate else {"RECEIVED": 1}
    assert await setup.statuses() == expected
    assert setup.left_in_inbox() == []
    # It may be queued twice, which the processor recognises, but never not at all.
    original = (await setup.interchanges())[0]
    assert set(await setup.queued()) == {str(original.id)}


async def test_a_new_upload_after_a_crash_at_the_last_step_is_a_duplicate(
    setup: Setup, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first file was moved, but the crash came before that was written down."""
    setup.upload("order.edi", order(1))
    crash_instead(monkeypatch, PartnerFiles, "move_to_processed", after=True)
    with pytest.raises(Crash):
        await setup.poll()
    setup.upload("order.edi", order(1), modified=1_800_000_060)
    await setup.poll()
    assert await setup.statuses() == {"RECEIVED": 1, "DUPLICATE": 1}
