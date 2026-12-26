"""From a file in the inbox to JSON and an answer in the outbox."""

import re
import shutil
from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.e2e.conftest import ROOT, SAMPLES, Partner, Stack, eventually

INVALID = sorted((SAMPLES / "invalid").glob("*/*.edi"))


async def answer_to(partner: Partner, stack: Stack, name: str) -> bytes | None:
    """The CONTRL that belongs to a file, once it is there. None if none is possible."""

    async def finished() -> list[dict[str, object]]:
        rows = stack.rows(
            "SELECT a.file_name FROM interchanges i JOIN messages m ON m.interchange_id = i.id"
            " LEFT JOIN acknowledgements a ON a.interchange_id = i.id"
            " WHERE i.source_name = %s AND m.status NOT IN ('RECEIVED', 'VALIDATED')"
            " AND (a.id IS NULL OR a.sent_at IS NOT NULL)",
            name,
        )
        assert rows, f"{name} isn't finished"
        return rows

    file_name = (await eventually(finished))[0]["file_name"]
    if file_name is None:
        return None
    async with partner.sftp.open(f"/outbox/{file_name}", "rb") as file:
        data: object = await file.read()
    assert isinstance(data, bytes)
    return data


def with_reference(data: bytes, reference: str) -> bytes:
    """The same file under a new control reference, so it isn't a duplicate of an earlier run."""
    found = re.search(rb"UNB\+(?:[^+']*\+){4}([^+':]+)", data)
    # Without a reference in UNB, change the order number instead.
    return data.replace(found[1] if found else b"1001", reference.encode())


async def test_a_valid_order_is_mapped_and_accepted(
    stack: Stack, partner_a: Partner, run: str
) -> None:
    data = (SAMPLES / "valid" / "messages" / "orders.edi").read_bytes()
    await partner_a.upload(f"{run}.edi", with_reference(data, run))
    answer = await answer_to(partner_a, stack, f"{run}.edi")
    assert answer is not None
    assert re.search(rb"UCI\+%s\+[^']*\+7'" % run.encode(), answer), "7 means accepted"
    (message,) = stack.rows(
        "SELECT m.* FROM messages m JOIN interchanges i ON i.id = m.interchange_id"
        " WHERE i.source_name = %s",
        f"{run}.edi",
    )
    assert message["document"]["number"] == "PO-2026-1001"
    assert message["document"]["lines"][0]["sku"] == "MILK-1L"
    history = stack.rows(
        "SELECT to_status, service FROM message_events WHERE message_id = %s ORDER BY id",
        message["id"],
    )
    assert [(row["to_status"], row["service"]) for row in history][:3] == [
        ("RECEIVED", "intake"),
        ("VALIDATED", "processor"),
        ("MAPPED", "processor"),
    ]


async def test_every_invalid_sample_is_rejected_with_its_error(
    stack: Stack, partner_a: Partner, run: str
) -> None:
    files = {f"{run}-{p.parent.name}-{p.stem}.edi": p.read_bytes() for p in INVALID}
    # Needs the order, which the first test of this module or an earlier run has sent.
    files = {
        name: with_reference(data, f"{run}{number}")
        for number, (name, data) in enumerate(files.items())
    }
    await partner_a.upload_all(files)
    unanswered = []
    for name in files:
        answer = await answer_to(partner_a, stack, name)
        rejected = stack.rows(
            "SELECT m.issues FROM messages m JOIN interchanges i ON i.id = m.interchange_id"
            " WHERE i.source_name = %s AND m.status = 'REJECTED'",
            name,
        )
        assert rejected, name
        assert all(row["issues"] for row in rejected), name
        if answer is None:
            unanswered.append(name.removeprefix(f"{run}-").removesuffix(".edi"))
        else:
            # An error code is in UCI or UCM after the action, or in UCS or UCD below them.
            found = re.search(rb"(UCI|UCM|UCF)\+[^']*\+4\+\d+|UCS\+\d+\+\d+|UCD\+\d+", answer)
            assert found, f"{name}: {answer!r}"
    assert unanswered == [
        "envelope-interchange-header-missing",
        "envelope-interchange-recipient-missing",
        "envelope-interchange-reference-missing",
        "envelope-interchange-sender-missing",
    ]


async def test_a_file_with_a_thousand_orders(stack: Stack, partner_a: Partner, run: str) -> None:
    data = with_reference((SAMPLES / "valid" / "messages" / "orders.edi").read_bytes(), run)
    start, end = data.index(b"UNH+"), data.index(b"UNZ+")
    orders = [
        data[start:end]
        .replace(b"UNH+1+", b"UNH+%d+" % n)
        .replace(b"UNT+22+1'", b"UNT+22+%d'" % n)
        .replace(b"PO-2026-1001", b"%s-%d" % (run.encode(), n))
        for n in range(1, 1001)
    ]
    whole = data[:start] + b"".join(orders) + data[end:].replace(b"UNZ+1+", b"UNZ+1000+")
    await partner_a.upload(f"{run}.edi", whole)

    async def all_mapped() -> None:
        done = stack.statuses(run)
        assert sum(done.values()) == 1000
        assert not {"RECEIVED", "VALIDATED"} & set(done)

    await eventually(all_mapped, 120)
    assert not {"REJECTED", "FAILED"} & set(stack.statuses(run))


# --- A new partner --------------------------------------------------------------------------


@pytest.fixture
def folder_of_partner_c() -> Iterator[Path]:
    folder = ROOT / "mappings" / "partners" / "partner-c"
    if folder.exists():
        pytest.skip("partner C is already set up")
    shutil.copytree(SAMPLES / "partners" / "partner-c" / "mapping", folder)
    yield folder
    shutil.rmtree(folder)


async def test_a_new_partner_needs_only_a_folder_and_an_account(
    stack: Stack, partner_c: Partner, folder_of_partner_c: Path, run: str
) -> None:
    data = (SAMPLES / "partners" / "partner-c" / "orders.edi").read_bytes()
    await partner_c.upload(f"{run}.edi", with_reference(data, run))
    answer = await answer_to(partner_c, stack, f"{run}.edi")
    assert answer is not None
    assert b"+7'" in answer
    (row,) = stack.rows(
        "SELECT m.document FROM messages m JOIN interchanges i ON i.id = m.interchange_id"
        " WHERE i.source_name = %s",
        f"{run}.edi",
    )
    assert row["document"]["buyer"]["name"] == "Cityfrisch KG"
