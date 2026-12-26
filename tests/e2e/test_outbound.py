"""From a partner's order to our order response, and to their confirmation."""

import re
from datetime import datetime
from pathlib import Path

import httpx
import pytest
from playwright.async_api import Page, expect
from pydifact.segmentcollection import Interchange as PydifactInterchange

from confirm import answer
from edi_core import (
    DEFAULT_RULES,
    Directory,
    check_business_rules,
    load_directory,
    parse,
    validate,
)
from tests.e2e.conftest import ROOT, Partner, Stack, eventually
from tests.e2e.test_dashboard import page, visitor  # noqa: F401
from tests.e2e.test_delivery import erp  # noqa: F401
from tests.e2e.test_intake import orders


@pytest.fixture(scope="session")
def directory() -> Directory:
    return load_directory(ROOT / "specs")


async def response_to(partner: Partner, number: str) -> tuple[str, bytes]:
    """The order response in the partner's outbox that names this order."""

    async def there() -> tuple[str, bytes]:
        for name in await partner.files("/outbox", "ORDRSP_"):
            assert name.endswith(".edi"), "a half-written file is visible under its final place"
            async with partner.sftp.open(f"/outbox/{name}", "rb") as file:
                data: object = await file.read()
            assert isinstance(data, bytes)
            if f"RFF+ON:{number}'".encode() in data:
                return name, data
        raise AssertionError(f"no response to {number}")

    return await eventually(there)


def our_status(stack: Stack, number: str) -> str:
    (row,) = stack.rows(
        "SELECT status FROM messages WHERE direction = 'out' AND order_number = %s", number
    )
    return str(row["status"])


@pytest.mark.filterwarnings("ignore::pydifact.exceptions.MissingImplementationWarning")
async def test_partner_a_gets_a_valid_order_response_and_confirms_it(
    stack: Stack, partner_a: Partner, directory: Directory, run: str
) -> None:
    await partner_a.upload_all(orders(run, 1))
    name, data = await response_to(partner_a, f"{run}-0")
    file = parse(data)
    assert validate(file, directory) == ()
    assert check_business_rules(file, directory, DEFAULT_RULES, datetime.now().date(), {}) == ()
    (seen,) = PydifactInterchange.from_str(data.decode("latin-1")).get_messages()
    assert seen.type == "ORDRSP"
    assert b"BGM+231+OR-" in data
    assert b"+29'" in data

    assert our_status(stack, f"{run}-0") == "SENT"
    await partner_a.upload(f"{run}-contrl.edi", answer(data, directory, datetime.now()))
    await partner_a.sftp.remove(f"/outbox/{name}")

    async def confirmed() -> None:
        assert our_status(stack, f"{run}-0") == "ACKNOWLEDGED"

    await eventually(confirmed)


async def test_a_rejected_order_carries_the_rejection_to_the_partner(
    stack: Stack,
    partner_a: Partner,
    erp: httpx.AsyncClient,  # noqa: F811
    run: str,
) -> None:
    decisions = {f"{run}-0": "rejected", f"{run}-1": "changed"}
    (await erp.patch("/admin/switches", json={"decisions": decisions})).raise_for_status()
    await partner_a.upload_all(orders(run, 2))
    _, rejected = await response_to(partner_a, f"{run}-0")
    assert re.search(rb"BGM\+231\+[^+]+\+27'", rejected)
    assert re.findall(rb"LIN\+\d\+(\d)", rejected) == [b"7", b"7"]
    assert b"FTX+ACD+++The requested delivery date can?'t be met'" in rejected
    _, changed = await response_to(partner_a, f"{run}-1")
    assert re.search(rb"BGM\+231\+[^+]+\+30'", changed)
    assert re.findall(rb"LIN\+\d\+(\d)", changed) == [b"3", b"5"]


async def test_a_refusal_is_corrected_on_the_dashboard(
    stack: Stack,
    partner_a: Partner,
    directory: Directory,
    page: Page,  # noqa: F811
    run: str,
    tmp_path: Path,
) -> None:
    await partner_a.upload_all(orders(run, 1))
    name, data = await response_to(partner_a, f"{run}-0")
    refusal = answer(data, directory, datetime.now(), refuse=True)
    await partner_a.upload(f"{run}-contrl.edi", refusal)
    await partner_a.sftp.remove(f"/outbox/{name}")

    async def refused() -> None:
        assert our_status(stack, f"{run}-0") == "REJECTED"

    await eventually(refused)
    await page.get_by_role("link", name="Undelivered").click()
    section = page.get_by_role("region", name="Refused by the partner")
    await section.get_by_role("link", name=run).click()
    await expect(page.get_by_role("heading", name="What the partner gets")).to_be_visible()
    await expect(page.get_by_text("The partner refused this message")).to_be_visible()
    await expect(page.get_by_text("Invalid value (segment 2, element 4)")).to_be_visible()
    await page.get_by_role("button", name="Reprocess").click()
    await expect(page.get_by_text("They haven't confirmed it yet")).to_be_visible(timeout=15_000)
    new_name, new = await response_to(partner_a, f"{run}-0")
    assert new_name != name
    assert parse(new).header.value(5) != parse(data).header.value(5)
