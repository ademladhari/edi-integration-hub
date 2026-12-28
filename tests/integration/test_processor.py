"""The processor on a real database, broker and SFTP connection."""

import asyncio
import hashlib
import re
import shutil
import time
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from aio_pika.abc import AbstractChannel
from sqlalchemy import select

from edi_core import Directory, load_directory, parse, read_header, validate
from hub_common import queues
from hub_common.archive import Archive
from hub_common.db import Sessions
from hub_common.lifecycle import Status, change_status, record_received
from hub_common.models import Acknowledgement, Interchange, Message, MessageEvent, Partner
from hub_common.settings import HubSettings
from hub_common.sftp import PartnerFiles, open_account
from hub_common.text import storable
from hub_processor.service import Processor
from tests.integration.conftest import Crash, SftpServer, crash_instead, drain

ROOT = Path(__file__).parents[2]
VALID = ROOT / "tests" / "samples" / "valid" / "messages"
INVALID = ROOT / "tests" / "samples" / "invalid"


@pytest.fixture(scope="session")
def directory() -> Directory:
    return load_directory(ROOT / "specs")


class Setup:
    """A new partner with partner A's mappings, and a processor."""

    def __init__(
        self,
        partner: str,
        account: Path,
        folder: Path,
        archive: Archive,
        processor: Processor,
        sessions: Sessions,
        channel: AbstractChannel,
    ) -> None:
        self.partner, self.account, self.folder = partner, account, folder
        self.archive, self.processor = archive, processor
        self.sessions, self.channel = sessions, channel

    async def receive(self, data: bytes) -> UUID:
        """What intake does with a file."""
        sha256 = hashlib.sha256(data).hexdigest()
        header = read_header(data)
        async with self.sessions.begin() as session:
            interchange = Interchange(
                id=uuid4(),
                partner_id=self.partner,
                control_reference=storable(header.value(5)) if header else "",
                sha256=sha256,
                archive_path=self.archive.store(self.partner, sha256, data),
                size=len(data),
                source_name="test.edi",
                source_modified=0,
            )
            session.add(interchange)
            await session.flush()
            message = Message(
                id=uuid4(), interchange_id=interchange.id, position=1, partner_id=self.partner
            )
            record_received(session, message, "intake")
        return interchange.id

    async def process(self, data: bytes) -> UUID:
        interchange_id = await self.receive(data)
        await self.processor.process(interchange_id)
        return interchange_id

    async def messages(self, interchange_id: UUID) -> list[Message]:
        query = select(Message).where(Message.interchange_id == interchange_id)
        async with self.sessions() as session:
            return list(await session.scalars(query.order_by(Message.position)))

    async def statuses(self, interchange_id: UUID) -> list[str]:
        return [message.status for message in await self.messages(interchange_id)]

    async def queued(self) -> list[str]:
        return [body["message_id"] for body in await drain(self.channel, queues.MAPPED)]

    def outbox(self) -> list[bytes]:
        return [p.read_bytes() for p in sorted((self.account / "outbox").iterdir())]


@pytest.fixture
async def setup(
    settings: HubSettings,
    sessions: Sessions,
    channel: AbstractChannel,
    sftp_server: SftpServer,
    directory: Directory,
    tmp_path: Path,
) -> Setup:
    partner = f"partner-{uuid4().hex[:8]}"
    async with sessions.begin() as session:
        session.add(Partner(id=partner, name="Test"))
    folder = tmp_path / "partners" / partner
    shutil.copytree(ROOT / "mappings" / "partners" / "partner-a", folder)
    archive = Archive(settings.archive)
    processor = Processor(
        sessions,
        channel,
        archive,
        lambda name: open_account(sftp_server.settings, name),
        directory,
        tmp_path,
    )
    account = sftp_server.add_account(partner)
    return Setup(partner, account, folder, archive, processor, sessions, channel)


def valid(name: str) -> bytes:
    return (VALID / f"{name}.edi").read_bytes()


def messages_of(data: bytes) -> bytes:
    """A file without its envelope."""
    return data[data.index(b"UNH+") : data.index(b"UNZ+")]


def file_of(*messages: bytes) -> bytes:
    """One file that holds these messages, numbered from 1."""
    data = valid("orders")
    body = b"".join(
        re.sub(rb"UNT\+(\d+)\+1'", rb"UNT+\g<1>+%d'" % n, one.replace(b"UNH+1+", b"UNH+%d+" % n))
        for n, one in enumerate(messages, 1)
    )
    end = data[data.index(b"UNZ+") :].replace(b"UNZ+1+", b"UNZ+%d+" % len(messages))
    return data[: data.index(b"UNH+")] + body + end


# --- Results --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "number"),
    [("orders", "PO-2026-1001"), ("desadv", "DA-2027-0042"), ("invoic", "RE-2027-0815")],
)
async def test_a_valid_message_is_mapped_queued_and_accepted(
    setup: Setup, directory: Directory, name: str, number: str
) -> None:
    interchange_id = await setup.process(valid(name))
    (message,) = await setup.messages(interchange_id)
    assert message.status == Status.MAPPED
    assert (message.message_type, message.reference) == (name.upper(), "1")
    assert (message.document_number, message.order_number) == (number, "PO-2026-1001")
    assert message.document is not None
    assert message.document["number"] == number
    assert message.issues == []
    assert await setup.queued() == [str(message.id)]
    (answer,) = setup.outbox()
    contrl = parse(answer)
    assert validate(contrl, directory) == ()
    assert b"UCI+" in answer
    assert answer.count(b"UCM") == 0
    assert contrl.messages[0].body[0].value(4) == "7"  # accepted


@pytest.mark.parametrize(
    "path", sorted(INVALID.glob("*/*.edi")), ids=lambda path: f"{path.parent.name}-{path.stem}"
)
async def test_every_invalid_sample_is_rejected_with_a_reason(
    setup: Setup, directory: Directory, path: Path
) -> None:
    if path.stem == "despatched-too-much":
        await setup.process(valid("orders"))
        for file in (setup.account / "outbox").iterdir():
            file.unlink()
        await setup.queued()
    interchange_id = await setup.process(path.read_bytes())
    messages = await setup.messages(interchange_id)
    rejected = [message for message in messages if message.status == Status.REJECTED]
    accepted = [message for message in messages if message.status != Status.REJECTED]
    assert rejected
    for message in rejected:
        assert any(issue["severity"] == "error" for issue in message.issues)
    assert await setup.queued() == [str(message.id) for message in accepted]
    unanswerable = {
        "interchange-header-missing", "interchange-sender-missing",
        "interchange-recipient-missing", "interchange-reference-missing",

    }  # fmt: skip
    answers = setup.outbox()
    if not answers:
        assert path.stem in unanswerable, "the partner must hear about it"
        return
    contrl = parse(answers[0])
    assert validate(contrl, directory) == ()
    codes = [segment.tag for segment in contrl.messages[0].body]
    actions = [s.value(4 if s.tag == "UCI" else 3) for s in contrl.messages[0].body[:1]]
    assert "UCM" in codes or "UCF" in codes or actions == ["4"]


async def test_one_bad_order_does_not_stop_the_others(setup: Setup) -> None:
    """Three orders in one file. The second has a quantity that isn't a number."""
    data = interchange_of(3).replace(b"QTY+21:500:PCE", b"QTY+21:500:PCE", 1)
    parts = data.split(b"QTY+21:500:PCE")
    data = parts[0] + b"QTY+21:500:PCE" + parts[1] + b"QTY+21:5OO:PCE" + parts[2]
    data += b"QTY+21:500:PCE" + parts[3]
    interchange_id = await setup.process(data)
    messages = await setup.messages(interchange_id)
    assert [m.status for m in messages] == ["MAPPED", "REJECTED", "MAPPED"]
    assert [m.document_number for m in messages] == ["PO-1", "PO-2", "PO-3"]
    assert messages[1].issues[0]["code"] == "INVALID_TYPE"
    assert await setup.queued() == [str(messages[0].id), str(messages[2].id)]
    (answer,) = setup.outbox()
    assert answer.count(b"UCM+") == 1
    assert b"UCM+2+" in answer


async def test_a_broken_neighbour_does_not_hide_a_wrong_invoice(setup: Setup) -> None:
    """The invoice's total is wrong. That must be found although another message can't be read."""
    order = messages_of(valid("orders")).replace(b"QTY+21:500", b"QTY+21:5OO")
    invoice = messages_of(valid("invoic"))
    wrong = re.sub(rb"MOA\+77:[0-9.]+", b"MOA+77:99999.00", invoice)
    assert wrong != invoice
    interchange_id = await setup.process(file_of(order, wrong))
    _, message = await setup.messages(interchange_id)
    assert await setup.statuses(interchange_id) == ["REJECTED", "REJECTED"]
    assert [issue["code"] for issue in message.issues] == ["WRONG_INVOICE_TOTAL"]
    assert await setup.queued() == []
    (answer,) = setup.outbox()
    assert answer.count(b"UCM+") == 2


@pytest.mark.parametrize(
    ("name", "old"),
    [
        ("desadv", b"ON:PO-2026-1001"),
        ("orders", b"PO-2026-1001"),
        ("orders", b"UNH+1"),
        ("orders", b"UN'"),
        ("orders", b"ORD0001"),
        ("orders", b"9521000000018:14"),
    ],
)
async def test_a_zero_byte_is_rejected_wherever_it_is(setup: Setup, name: str, old: bytes) -> None:
    """PostgreSQL can't store one, so it must never get that far."""
    data = valid(name).replace(old, old[:-1] + b"\x00" + old[-1:])
    interchange_id = await setup.process(data)
    (message,) = await setup.messages(interchange_id)
    assert message.status == Status.REJECTED
    assert "INVALID_CHARACTER" in [issue["code"] for issue in message.issues]


async def test_with_broken_rules_a_file_waits_until_they_are_corrected(setup: Setup) -> None:
    rules = setup.folder / "rules.yaml"
    good = rules.read_text()
    rules.write_text("rules:\n  line-amuont: off\n")
    interchange_id = await setup.process(interchange_of(2))
    (message,) = await setup.messages(interchange_id)
    assert (message.status, message.document_number) == (Status.FAILED, "PO-1")
    async with setup.sessions() as session:
        event = await session.scalar(
            select(MessageEvent)
            .where(MessageEvent.message_id == message.id)
            .order_by(MessageEvent.id.desc())
            .limit(1)
        )
    assert event is not None
    assert "rules.yaml: unknown rules: line-amuont" in event.detail["error"]
    assert await setup.queued() == []
    assert setup.outbox() == [], "we can't say yet whether the file is right"
    # An order that wasn't checked is no basis for a despatch advice.
    rules.write_text(good)
    notice = valid("desadv").replace(b"PO-2026-1001", b"PO-1").replace(b"+12:500", b"+12:999")
    assert await setup.statuses(await setup.process(notice)) == ["MAPPED"]

    async with setup.sessions.begin() as session:
        again = await session.get_one(Message, message.id)
        change_status(session, again, Status.RECEIVED, "api")
    await setup.processor.process(interchange_id)
    assert await setup.statuses(interchange_id) == ["MAPPED", "MAPPED"]


async def test_a_mapping_error_fails_the_message_until_the_mapping_is_fixed(setup: Setup) -> None:
    products = setup.folder / "products.csv"
    good = products.read_text()
    products.write_text(good.replace("9522000010021,BUTTER-250G\n", ""))
    interchange_id = await setup.process(valid("orders"))
    (message,) = await setup.messages(interchange_id)
    assert message.status == Status.FAILED
    assert await setup.queued() == []
    assert parse(setup.outbox()[0]).messages[0].body[0].value(4) == "7", "it is our fault"
    async with setup.sessions() as session:
        event = await session.scalar(
            select(MessageEvent)
            .where(MessageEvent.message_id == message.id)
            .order_by(MessageEvent.id.desc())
            .limit(1)
        )
    assert event is not None
    assert "'9522000010021' is not in products.csv" in event.detail["error"]

    products.write_text(good)
    async with setup.sessions.begin() as session:
        again = await session.get_one(Message, message.id)
        change_status(session, again, Status.VALIDATED, "api")
    await setup.processor.process(interchange_id)
    assert await setup.statuses(interchange_id) == ["MAPPED"]
    assert await setup.queued() == [str(message.id)]
    assert len(setup.outbox()) == 1, "the partner is answered once"


async def test_a_partner_can_have_other_rules(setup: Setup) -> None:
    data = (INVALID / "business" / "gtin-check-digit.edi").read_bytes()
    (setup.folder / "rules.yaml").write_text("rules:\n  gtin-check-digit: warning\n")
    (message,) = await setup.messages(await setup.process(data))
    assert [issue["severity"] for issue in message.issues] == ["warning"]
    assert message.status == Status.FAILED  # accepted, but the item isn't in products.csv


# --- Despatch advices against orders --------------------------------------------------------


def despatch(number: int, quantity: int) -> bytes:
    data = valid("desadv").replace(b"DES0001", b"DES%04d" % number)
    return data.replace(b"QTY+12:500", b"QTY+12:%d" % quantity)


async def test_despatches_use_up_the_order(setup: Setup) -> None:
    orders = valid("orders").replace(b"QTY+21:120", b"QTY+21:960")
    orders = orders.replace(b"MOA+203:258.00", b"MOA+203:2064.00")
    orders = orders.replace(b"MOA+79:703.00", b"MOA+79:2509.00")
    assert await setup.statuses(await setup.process(orders)) == ["MAPPED"]
    assert await setup.statuses(await setup.process(despatch(1, 300))) == ["MAPPED"]
    too_much = await setup.process(despatch(2, 201))
    (message,) = await setup.messages(too_much)
    assert message.status == Status.REJECTED
    assert "201 of item 9522000010014" in message.issues[0]["message"]
    assert "has 200" in message.issues[0]["message"]
    # What was rejected doesn't count, so the rest can still be sent.
    assert await setup.statuses(await setup.process(despatch(3, 200))) == ["MAPPED"]


async def test_if_an_order_number_is_used_twice_the_newest_order_counts(setup: Setup) -> None:
    more = valid("orders").replace(b"ORD0001", b"ORD0002").replace(b"QTY+21:500", b"QTY+21:800")
    more = more.replace(b"MOA+203:445.00", b"MOA+203:712.00").replace(b":703.00", b":970.00")
    await setup.process(valid("orders"))
    assert await setup.statuses(await setup.process(more)) == ["MAPPED"]
    assert await setup.statuses(await setup.process(despatch(1, 700))) == ["MAPPED"]


async def test_one_despatch_for_two_orders_uses_up_both(setup: Setup) -> None:
    one, two = (
        messages_of(valid("orders")).replace(b"PO-2026-1001", n) for n in (b"PO-1", b"PO-2")
    )
    await setup.process(file_of(one, two))
    # The header names PO-1. The butter on the second line belongs to PO-2.
    mixed = valid("desadv").replace(b"PO-2026-1001", b"PO-1")
    mixed = mixed.replace(b"QTY+12:120:PCE'", b"QTY+12:120:PCE'RFF+ON:PO-2'")
    mixed = mixed.replace(b"UNT+16+", b"UNT+17+")
    assert await setup.statuses(await setup.process(mixed)) == ["MAPPED"]
    again = despatch(2, 500).replace(b"PO-2026-1001", b"PO-2")
    (message,) = await setup.messages(await setup.process(again))
    assert message.status == Status.REJECTED
    assert [issue["message"] for issue in message.issues] == [
        "120 of item 9522000010021 are despatched, but order PO-2 has 0"
    ]


async def test_two_despatches_in_one_file_cannot_both_take_the_last_item(setup: Setup) -> None:
    await setup.process(valid("orders"))
    notice = messages_of(valid("desadv"))
    both = await setup.process(file_of(notice, notice))
    assert await setup.statuses(both) == ["MAPPED", "REJECTED"]


async def test_a_rejected_order_beside_the_real_one_does_not_count(setup: Setup) -> None:
    """Both have the same number, and only the second is broken."""
    order = messages_of(valid("orders"))
    await setup.process(file_of(order, order.replace(b"QTY+21:500", b"QTY+21:5OO")))
    assert await setup.statuses(await setup.process(despatch(1, 500))) == ["MAPPED"]


async def test_two_despatches_at_once_cannot_both_take_the_last_item(setup: Setup) -> None:
    await setup.process(valid("orders"))
    ids = [await setup.receive(despatch(number, 500)) for number in range(1, 5)]
    await asyncio.gather(*(setup.processor.process(one) for one in ids))
    statuses = sorted([(await setup.statuses(one))[0] for one in ids])
    assert statuses == ["MAPPED", "REJECTED", "REJECTED", "REJECTED"]


# --- Size -----------------------------------------------------------------------------------


def interchange_of(count: int) -> bytes:
    """One file with many orders."""
    data = valid("orders")
    start, end = data.index(b"UNH+"), data.index(b"UNZ+")
    message = data[start:end]
    body = b"".join(
        message.replace(b"UNH+1+", b"UNH+%d+" % n)
        .replace(b"+1'\nUNZ", b"")
        .replace(b"UNT+22+1'", b"UNT+22+%d'" % n)
        .replace(b"PO-2026-1001", b"PO-%d" % n)
        for n in range(1, count + 1)
    )
    return data[:start] + body + data[end:].replace(b"UNZ+1+", b"UNZ+%d+" % count)


async def test_a_file_with_a_thousand_messages(setup: Setup) -> None:
    start = time.monotonic()
    interchange_id = await setup.process(interchange_of(1000))
    duration = time.monotonic() - start
    messages = await setup.messages(interchange_id)
    assert [m.position for m in messages] == list(range(1, 1001))
    assert {m.status for m in messages} == {"MAPPED"}
    assert messages[999].document_number == "PO-1000"
    assert await setup.queued() == [str(message.id) for message in messages]
    assert len(setup.outbox()) == 1
    assert duration < 60


# --- Crashes and repeats --------------------------------------------------------------------


async def test_a_second_notice_changes_nothing_after_delivery(setup: Setup) -> None:
    interchange_id = await setup.process(valid("orders"))
    (message,) = await setup.messages(interchange_id)
    await setup.queued()
    async with setup.sessions.begin() as session:
        row = await session.get_one(Message, message.id)
        change_status(session, row, Status.DELIVERED, "delivery")
    for answer in (setup.account / "outbox").iterdir():
        answer.unlink()  # the partner collected it
    await setup.processor.process(interchange_id)
    assert await setup.statuses(interchange_id) == ["DELIVERED"]
    assert await setup.queued() == []
    assert setup.outbox() == []


async def test_two_processors_on_one_file(setup: Setup) -> None:
    interchange_id = await setup.receive(interchange_of(3))
    await asyncio.gather(*(setup.processor.process(interchange_id) for _ in range(4)))
    assert await setup.statuses(interchange_id) == ["MAPPED"] * 3
    assert len(set(await setup.queued())) == 3
    assert len(setup.outbox()) == 1


@pytest.mark.parametrize("after", [False, True], ids=["before", "after"])
@pytest.mark.parametrize("step", ["_check", "_map", "_queue", "_send_answer", "put_in_outbox"])
async def test_a_crash_at_any_point_is_repaired_by_the_next_try(
    setup: Setup, monkeypatch: pytest.MonkeyPatch, step: str, after: bool
) -> None:
    interchange_id = await setup.receive(interchange_of(3))
    target = PartnerFiles if step == "put_in_outbox" else Processor
    crash_instead(monkeypatch, target, step, after)
    with pytest.raises(Crash):
        await setup.processor.process(interchange_id)
    await setup.processor.process(interchange_id)
    messages = await setup.messages(interchange_id)
    assert [message.status for message in messages] == ["MAPPED"] * 3
    assert set(await setup.queued()) == {str(message.id) for message in messages}
    assert len(setup.outbox()) == 1
    async with setup.sessions() as session:
        answers = await session.scalars(
            select(Acknowledgement).where(Acknowledgement.interchange_id == interchange_id)
        )
        assert [answer.sent_at is not None for answer in answers] == [True]


async def test_an_unreachable_outbox_does_not_hold_up_the_order(setup: Setup) -> None:
    outbox = setup.account / "outbox"
    outbox.rename(setup.account / "elsewhere")
    interchange_id = await setup.receive(valid("orders"))
    with pytest.raises(Exception, match="No such file"):
        await setup.processor.process(interchange_id)
    assert await setup.statuses(interchange_id) == ["MAPPED"]
    assert len(await setup.queued()) == 1
    (setup.account / "elsewhere").rename(outbox)
    await setup.processor.process(interchange_id)
    assert len(setup.outbox()) == 1
