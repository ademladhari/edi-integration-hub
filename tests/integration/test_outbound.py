"""Order responses on their whole way: ERP, database, outbox, and the partner's CONTRL back."""

import hashlib
import random
import shutil
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
from aio_pika.abc import AbstractChannel
from prometheus_client import REGISTRY
from sqlalchemy import func, select

from edi_core import (
    Directory,
    ErrorCode,
    Issue,
    acknowledge,
    load_directory,
    parse,
    serialize,
    validate,
)
from hub_common.archive import Archive
from hub_common.db import Sessions
from hub_common.lifecycle import Status, change_status, record_received
from hub_common.models import Acknowledgement, Interchange, Message, MessageEvent, Partner
from hub_common.partners import PartnerFolder
from hub_common.settings import HubSettings
from hub_common.sftp import PartnerFiles, open_account
from hub_erp_mock.app import create_app
from hub_erp_mock.store import Store
from hub_outbound.service import Outbound, report_limits
from hub_processor.service import Processor
from tests.integration.conftest import Crash, SftpServer, crash_instead

ROOT = Path(__file__).parents[2]
ORDER = (ROOT / "tests" / "samples" / "valid" / "messages" / "orders.edi").read_bytes()


@pytest.fixture(scope="session")
def directory() -> Directory:
    return load_directory(ROOT / "specs")


class Setup:
    """A new partner with partner A's files, a processor, a pretend ERP and the outbound service."""

    def __init__(
        self, partner: str, account: Path, folder: Path, archive: Archive, sessions: Sessions,
        processor: Processor, outbound: Outbound, erp: httpx.AsyncClient, directory: Directory,
    ) -> None:  # fmt: skip
        self.partner, self.account, self.folder = partner, account, folder
        self.archive, self.sessions, self.processor = archive, sessions, processor
        self.outbound, self.erp, self.directory = outbound, erp, directory
        self.received = 0

    async def receive(self, data: bytes) -> UUID:
        """A file that went through intake and the processor. Returns its message."""
        sha256 = hashlib.sha256(data).hexdigest()
        self.received += 1
        async with self.sessions.begin() as session:
            interchange = Interchange(
                id=uuid4(), partner_id=self.partner, control_reference=f"R{self.received}",
                sha256=sha256, archive_path=self.archive.store(self.partner, sha256, data),
                size=len(data), source_name="test.edi", source_modified=0,
            )  # fmt: skip
            session.add(interchange)
            await session.flush()
            message = Message(
                id=uuid4(), interchange_id=interchange.id, position=1, partner_id=self.partner
            )
            record_received(session, message, "intake")
        await self.processor.process(interchange.id)
        return message.id

    async def order(self, number: str = "PO-1", decision: str = "accepted") -> UUID:
        """An order that the ERP has received, with this answer."""
        found = await self.erp.patch("/admin/switches", json={"decisions": {number: decision}})
        found.raise_for_status()
        message_id = await self.receive(ORDER.replace(b"PO-2026-1001", number.encode()))
        order = await self.message(message_id)
        assert order.status == "MAPPED"
        headers = {"Idempotency-Key": str(message_id)}
        delivered = await self.erp.post("/documents", json=order.document, headers=headers)
        delivered.raise_for_status()
        return message_id

    async def message(self, message_id: UUID) -> Message:
        async with self.sessions() as session:
            return await session.get_one(Message, message_id)

    async def responses(self) -> list[tuple[Message, Interchange]]:
        """Our messages to this partner, oldest first."""
        async with self.sessions() as session:
            rows = await session.execute(
                select(Message, Interchange)
                .join(Interchange)
                .where(Message.partner_id == self.partner, Message.direction == "out")
                .order_by(Message.created_at)
            )
            return [(row[0], row[1]) for row in rows]

    async def history(self, message: Message) -> list[tuple[str, dict[str, Any]]]:
        async with self.sessions() as session:
            events = await session.scalars(
                select(MessageEvent)
                .where(MessageEvent.message_id == message.id)
                .order_by(MessageEvent.id)
            )
            return [(event.to_status, event.detail) for event in events]

    def outbox(self) -> dict[str, bytes]:
        files = sorted((self.account / "outbox").iterdir())
        return {file.name: file.read_bytes() for file in files if file.name.startswith("ORDRSP")}

    def reply(self, data: bytes, refuse: bool = False, reference: str = "C1") -> bytes:
        """The partner's CONTRL for one of our files."""
        file = parse(data)
        issue = Issue(ErrorCode.UNKNOWN_CODE, "", file.messages[0].body[0].position, "BGM", 3)
        issues = [issue] if refuse else []
        made = acknowledge(file, issues, self.directory, reference, datetime(2026, 12, 26))
        assert made is not None
        return serialize(made)


@pytest.fixture
async def setup(
    settings: HubSettings, sessions: Sessions, channel: AbstractChannel, sftp_server: SftpServer,
    directory: Directory, tmp_path: Path,
) -> Setup:  # fmt: skip
    partner = f"partner-{uuid4().hex[:8]}"
    async with sessions.begin() as session:
        session.add(Partner(id=partner, name="Test"))
    folder = tmp_path / "partners" / partner
    shutil.copytree(ROOT / "mappings" / "partners" / "partner-a", folder)
    archive = Archive(settings.archive)

    def account(name: str) -> AbstractAsyncContextManager[PartnerFiles]:
        return open_account(sftp_server.settings, name)

    app = create_app(Store(tmp_path / "erp.sqlite"), random.Random(1))
    erp = httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://erp")
    return Setup(
        partner, sftp_server.add_account(partner), folder, archive, sessions,
        Processor(sessions, channel, archive, account, directory, tmp_path),
        Outbound(sessions, erp, archive, account, directory, tmp_path),
        erp, directory,
    )  # fmt: skip


# --- To the outbox --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("decision", "function"), [("accepted", b"29"), ("changed", b"30"), ("rejected", b"27")]
)
async def test_an_order_is_answered(setup: Setup, decision: str, function: bytes) -> None:
    order = await setup.order("PO-1", decision)
    await setup.outbound.run_once()
    ((message, file),) = await setup.responses()
    ((name, data),) = setup.outbox().items()
    assert name == f"ORDRSP_{file.control_reference}.edi" == file.source_name
    assert validate(parse(data), setup.directory) == ()
    assert b"BGM+231+OR-PO-1+" + function + b"'" in data
    assert b"RFF+ON:PO-1'" in data
    assert setup.archive.read(file.archive_path) == data
    assert (file.size, file.sha256) == (len(data), hashlib.sha256(data).hexdigest())
    assert (message.status, message.answers) == ("SENT", order)
    assert (message.document_number, message.order_number) == ("OR-PO-1", "PO-1")
    assert [status for status, _ in await setup.history(message)] == [
        *("CREATED", "VALIDATED", "SENT"),
    ]
    assert (await setup.erp.get("/order-responses")).json() == []


async def test_nothing_is_sent_twice(setup: Setup) -> None:
    await setup.order()
    for _ in range(3):
        await setup.outbound.run_once()
    assert len(await setup.responses()) == len(setup.outbox()) == 1


async def test_many_orders_in_one_go(setup: Setup) -> None:
    for number in range(12):
        await setup.order(f"PO-{number}")
    await setup.outbound.run_once()
    found = await setup.responses()
    assert {message.status for message, _ in found} == {"SENT"}
    assert len({file.control_reference for _, file in found}) == len(setup.outbox()) == 12


@pytest.mark.parametrize("after", [False, True], ids=["before", "after"])
@pytest.mark.parametrize("step", ["store", "tell the ERP", "archive", "upload"])
async def test_a_crash_anywhere_loses_nothing(
    setup: Setup, monkeypatch: pytest.MonkeyPatch, step: str, after: bool
) -> None:
    """The next round carries on, and the partner has the file once."""
    await setup.order()
    targets: dict[str, tuple[object, str]] = {
        "store": (Outbound, "_store"),
        "tell the ERP": (httpx.AsyncClient, "post"),
        "archive": (Outbound, "_prepare"),
        "upload": (PartnerFiles, "put_in_outbox"),
    }
    with monkeypatch.context() as patch:
        crash_instead(patch, *targets[step], after)
        with pytest.raises(Crash):
            await setup.outbound.run_once()
    await setup.outbound.run_once()
    ((message, file),) = await setup.responses()
    assert message.status == "SENT"
    assert [*setup.outbox()] == [file.source_name]
    assert (await setup.erp.get("/order-responses")).json() == []


# --- Trouble --------------------------------------------------------------------------------


async def test_the_erp_being_away_holds_up_nothing_else(setup: Setup) -> None:
    await setup.order()
    await setup.outbound.collect()
    (await setup.erp.patch("/admin/switches", json={"outage": True})).raise_for_status()
    await setup.outbound.run_once()
    assert len(setup.outbox()) == 1


async def test_an_unreachable_account_is_tried_again(
    setup: Setup, monkeypatch: pytest.MonkeyPatch
) -> None:
    await setup.order()

    def refuse(partner: str) -> AbstractAsyncContextManager[PartnerFiles]:
        raise OSError("connection refused")

    works: Callable[[str], AbstractAsyncContextManager[PartnerFiles]] = setup.outbound._open_account
    monkeypatch.setattr(setup.outbound, "_open_account", refuse)
    await setup.outbound.run_once()
    ((message, _),) = await setup.responses()
    assert (message.status, setup.outbox()) == ("VALIDATED", {})
    monkeypatch.setattr(setup.outbound, "_open_account", works)
    await setup.outbound.run_once()
    assert len(setup.outbox()) == 1


async def test_a_mistake_in_the_template_stops_the_message_and_not_the_others(
    setup: Setup,
) -> None:
    await setup.order("PO-1")
    products = setup.folder / "products.csv"
    right = products.read_text("utf-8")
    products.write_text(right.replace("BUTTER-250G", "BUTTER-500G"), "utf-8")
    await setup.outbound.run_once()
    ((message, _),) = await setup.responses()
    assert (message.status, setup.outbox()) == ("FAILED", {})
    ((_, _), (_, detail)) = await setup.history(message)
    assert detail["field"] == "lines[2].sku"
    assert "'BUTTER-250G' is not in products.csv" in detail["error"]

    products.write_text(right, "utf-8")
    await setup.order("PO-2")
    await setup.outbound.run_once()
    assert len(setup.outbox()) == 1

    async with setup.sessions.begin() as session:  # what "reprocess" does
        row = await session.get_one(Message, message.id)
        change_status(session, row, Status.CREATED, "api")
    await setup.outbound.run_once()
    assert len(setup.outbox()) == 2


async def test_an_invalid_result_is_never_sent(setup: Setup) -> None:
    path = setup.folder / "ordrsp.yaml"
    path.write_text(path.read_text("utf-8").replace("accepted: 29", "accepted: 9999"), "utf-8")
    await setup.order()
    await setup.outbound.run_once()
    ((message, file),) = await setup.responses()
    assert (message.status, file.archive_path, setup.outbox()) == ("FAILED", "", {})
    assert message.issues[0]["code"] == "TOO_LONG"


async def test_a_partner_without_a_template_gets_none(setup: Setup) -> None:
    (setup.folder / "ordrsp.yaml").unlink()
    await setup.order()
    await setup.outbound.run_once()
    assert await setup.responses() == []
    assert (await setup.erp.get("/order-responses")).json() == []


async def test_an_answer_to_an_unknown_order_blocks_nothing(setup: Setup) -> None:
    order = {"document_type": "order", "number": "X", "lines": []}
    for key in ("not-a-message", str(uuid4())):
        await setup.erp.post("/documents", json=order, headers={"Idempotency-Key": key})
    await setup.order()
    await setup.outbound.run_once()
    assert len(setup.outbox()) == 1
    assert (await setup.erp.get("/order-responses")).json() == []


# --- The partner's CONTRL -------------------------------------------------------------------


async def sent(setup: Setup) -> tuple[Message, bytes]:
    await setup.order()
    await setup.outbound.run_once()
    ((message, _),) = await setup.responses()
    (data,) = setup.outbox().values()
    return message, data


@pytest.mark.parametrize("refuse", [False, True])
async def test_the_partner_confirms_or_refuses(setup: Setup, refuse: bool) -> None:
    ours, data = await sent(setup)
    theirs = await setup.message(await setup.receive(setup.reply(data, refuse)))
    assert (theirs.status, theirs.answers) == ("MATCHED", ours.id)
    assert (theirs.message_type, theirs.order_number) == ("CONTRL", "PO-1")
    after = await setup.message(ours.id)
    assert after.status == ("REJECTED" if refuse else "ACKNOWLEDGED")
    _, detail = (await setup.history(ours))[-1]
    assert detail == ({"reasons": ["Invalid value (segment 2, element 4)"]} if refuse else {})
    async with setup.sessions() as session:  # a CONTRL is never answered, or it would never end
        query = select(func.count()).where(Acknowledgement.interchange_id == theirs.interchange_id)
        assert await session.scalar(query) == 0


async def test_only_the_first_answer_counts(setup: Setup) -> None:
    ours, data = await sent(setup)
    await setup.receive(setup.reply(data))
    second = await setup.message(await setup.receive(setup.reply(data, True, "C2")))
    assert second.status == "MATCHED"
    assert (await setup.message(ours.id)).status == "ACKNOWLEDGED"


@pytest.mark.parametrize("known_to", ["nobody", "another partner"])
async def test_a_contrl_about_a_file_we_never_sent_them(setup: Setup, known_to: str) -> None:
    ours, data = await sent(setup)
    if known_to == "nobody":
        data = data.replace(parse(data).header.value(5).encode(), b"H99999999")
    else:
        async with setup.sessions.begin() as session:
            session.add(Partner(id=f"{setup.partner}-2", name="Other"))
            await session.flush()
            file = await session.get_one(Interchange, ours.interchange_id)
            file.partner_id = f"{setup.partner}-2"
    message = await setup.message(await setup.receive(setup.reply(data)))
    assert message.status == "REJECTED"
    assert [issue["code"] for issue in message.issues] == ["UNKNOWN_REFERENCE"]
    assert (await setup.message(ours.id)).status == "SENT"


async def test_a_contrl_that_is_faster_than_our_own_database(
    setup: Setup, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The service stops right after the upload. The partner has the file, and confirms it."""
    await setup.order()
    with monkeypatch.context() as patch:
        crash_instead(patch, PartnerFiles, "put_in_outbox", True)
        with pytest.raises(Crash):
            await setup.outbound.run_once()
    ((ours, _),) = await setup.responses()
    assert ours.status == "VALIDATED"
    (data,) = setup.outbox().values()
    await setup.receive(setup.reply(data))
    assert [status for status, _ in await setup.history(ours)] == [
        *("CREATED", "VALIDATED", "SENT", "ACKNOWLEDGED"),
    ]


async def test_after_a_refusal_a_corrected_file_has_a_new_reference(setup: Setup) -> None:
    ours, data = await sent(setup)
    await setup.receive(setup.reply(data, refuse=True))
    async with setup.sessions.begin() as session:  # what "reprocess" does
        row = await session.get_one(Message, ours.id)
        change_status(session, row, Status.CREATED, "api")
    await setup.outbound.run_once()
    old, new = setup.outbox().values()
    assert parse(old).header.value(5) != parse(new).header.value(5)
    # The first file has been replaced, so a late answer to it says nothing about the new one.
    late = await setup.message(await setup.receive(setup.reply(old, reference="C2")))
    assert late.status == "REJECTED"
    await setup.receive(setup.reply(new, reference="C3"))
    assert (await setup.message(ours.id)).status == "ACKNOWLEDGED"


# --- Metrics --------------------------------------------------------------------------------


def test_the_limit_of_each_partner_is_reported() -> None:
    def limit() -> float | None:
        return REGISTRY.get_sample_value("hub_partner_confirm_limit_seconds", {"partner": "lim"})

    partner = PartnerFolder("lim", "Limit", True, Path(), confirm_within_hours=0.5)
    report_limits([partner])
    assert limit() == 1800
    report_limits([])
    assert limit() is None
