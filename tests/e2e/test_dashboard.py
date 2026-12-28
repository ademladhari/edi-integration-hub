"""The dashboard in a real browser, on the running stack. Clicks through what the demo shows."""

import os
import re
from collections.abc import AsyncIterator, Awaitable, Callable

import httpx
import pytest
from playwright.async_api import Page, async_playwright, expect

from tests.e2e.conftest import ROOT, SAMPLES, Partner, Stack, eventually
from tests.e2e.test_delivery import erp
from tests.e2e.test_intake import orders

__all__ = ["erp"]  # a fixture, used by name

expect.set_options(timeout=15_000)  # some parts of the page refresh every ten seconds


@pytest.fixture
async def visitor(stack: Stack) -> AsyncIterator[Page]:
    """A browser window at the dashboard, not logged in. Errors in the page fail the test."""
    async with async_playwright() as playwright:
        # CHROMIUM names another browser than the one `playwright install` puts there.
        browser = await playwright.chromium.launch(executable_path=os.environ.get("CHROMIUM"))
        page = await browser.new_page(viewport={"width": 1280, "height": 900})
        page.set_default_timeout(15_000)
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        await page.goto(f"http://127.0.0.1:{stack.env['API_PORT']}/")
        yield page
        await browser.close()
        assert errors == []


@pytest.fixture
async def page(visitor: Page, stack: Stack) -> Page:
    await visitor.get_by_label("Password").fill(stack.env["DASHBOARD_PASSWORD"])
    await visitor.get_by_role("button", name="Log in").click()
    await expect(visitor.get_by_role("heading", name="Messages")).to_be_visible()
    return visitor


def in_status(stack: Stack, run: str, **expected: int) -> Callable[[], Awaitable[None]]:
    async def check() -> None:
        assert stack.statuses(run) == expected

    return check


async def search(page: Page, number: str) -> None:
    await page.get_by_role("link", name="Messages", exact=True).click()
    await page.get_by_label("Document or order number").fill(number)


async def test_login(visitor: Page, stack: Stack) -> None:
    await visitor.get_by_label("Password").fill("wrong")
    await visitor.get_by_role("button", name="Log in").click()
    await expect(visitor.get_by_role("alert")).to_have_text(
        "The username or the password is wrong."
    )
    await visitor.get_by_label("Password").fill(stack.env["DASHBOARD_PASSWORD"])
    await visitor.get_by_role("button", name="Log in").click()
    await expect(visitor.get_by_role("heading", name="Messages")).to_be_visible()
    await visitor.get_by_role("button", name="Log out").click()
    await expect(visitor.get_by_label("Password")).to_be_visible()


async def test_a_new_file_appears_and_can_be_searched(
    page: Page, stack: Stack, partner_a: Partner, run: str
) -> None:
    await search(page, run)
    await expect(page.get_by_text("No message fits these filters.")).to_be_visible()
    await partner_a.upload_all(orders(run, 3))
    rows = page.locator("tbody tr")
    await expect(rows).to_have_count(6)  # orders and our responses, without reloading the page
    await expect(rows.filter(has_text="Delivered")).to_have_count(3)
    await page.get_by_label("Status").select_option("Rejected")
    await expect(page.get_by_text("No message fits these filters.")).to_be_visible()
    await page.get_by_label("Status").select_option("Delivered")
    await page.get_by_label("Partner").select_option("Testmarkt GmbH")
    await page.get_by_label("Type").select_option("Order")
    await page.get_by_label("Document or order number").fill(f"{run}-1")
    await expect(rows).to_have_count(1)
    await page.reload()  # the filters are in the address
    await expect(rows).to_have_count(1)
    await page.get_by_role("button", name="Clear filters").click()
    await expect(page.get_by_label("Document or order number")).to_have_value("")


async def test_the_page_of_a_delivered_message(
    page: Page, stack: Stack, partner_a: Partner, run: str
) -> None:
    await partner_a.upload_all(orders(run, 1))
    await search(page, run)
    await page.get_by_role("link", name=f"{run}-0", exact=True).click()
    await expect(page.get_by_role("heading", name=f"Order {run}-0")).to_be_visible()
    track = page.get_by_role("list", name="Way through the hub")
    await expect(track.locator("[aria-current=step]")).to_contain_text("Delivered")
    await expect(track.get_by_role("listitem")).to_have_count(4)

    raw = page.get_by_role("region", name="What the partner sent")
    value = page.locator("#segment-3 .value").first  # the 220 in BGM+220
    await value.hover()
    await expect(value.get_by_role("tooltip")).to_be_visible()
    await expect(value.get_by_role("tooltip")).to_contain_text("Document/message name, coded")
    await expect(value.get_by_role("tooltip")).to_contain_text("Order")
    await raw.get_by_role("button", name="Segment 3, BGM Beginning of message").click()
    await expect(raw.locator("dl")).to_contain_text(f"Document/message number{run}-0")

    await expect(page.get_by_role("region", name="What the ERP gets")).to_contain_text(
        re.compile(r'"document_type": "order",\s+"number": "' + run)
    )
    answer = page.get_by_role("region", name="Our answer to the partner")
    await expect(answer).to_contain_text("The file was accepted.")
    await expect(page.get_by_role("heading", name="1 delivery attempt")).to_be_visible()


async def test_the_failing_value_is_highlighted(
    page: Page, stack: Stack, partner_a: Partner, run: str
) -> None:
    data = (SAMPLES / "invalid" / "structure" / "letters-in-number.edi").read_bytes()
    data = data.replace(b"ORD0001", run.encode()).replace(b"PO-2026-1001", run.encode())
    await partner_a.upload(f"{run}.edi", data)
    await search(page, run)
    await expect(page.locator("tbody tr")).to_contain_text("Rejected")
    await page.get_by_role("link", name=run).click()
    broken = page.locator("#segment-12")
    await expect(broken.locator(".wrong")).to_contain_text("5OO")
    await expect(broken).to_contain_text("must be a number, not '5OO'")
    await expect(page.locator(".wrong")).to_have_count(1)
    await expect(page.get_by_text("Errors were reported.")).to_be_visible()


async def test_broken_rules_are_shown_and_the_file_is_reprocessed(
    page: Page, stack: Stack, partner_a: Partner, run: str
) -> None:
    rules = ROOT / "mappings" / "partners" / "partner-a" / "rules.yaml"
    good = rules.read_bytes()
    try:
        rules.write_bytes(b"rules:\n  line-amuont: off\n")
        await partner_a.upload_all(orders(run, 1))
        await eventually(in_status(stack, run, FAILED=1))
    finally:
        rules.write_bytes(good)
    await search(page, run)
    await page.get_by_role("link", name=f"{run}-0").click()
    await expect(page.get_by_text("unknown rules: line-amuont")).to_be_visible()
    await expect(page.get_by_text("Correct rules.yaml, then reprocess.")).to_be_visible()
    track = page.get_by_role("list", name="Way through the hub")
    await expect(track).not_to_contain_text(re.compile("Validated.*Failed"))
    await page.get_by_role("button", name="Reprocess").click()
    await expect(track.locator("[aria-current=step]")).to_contain_text("Delivered")


async def test_a_file_that_cannot_be_read_is_shown_with_the_place(
    page: Page, stack: Stack, partner_a: Partner, run: str
) -> None:
    data = (SAMPLES / "invalid" / "envelope" / "interchange-header-missing.edi").read_bytes()
    await partner_a.upload(f"{run}.edi", data.replace(b"1001", run.encode()))
    await eventually(in_status(stack, run, REJECTED=1))
    (row,) = stack.rows(
        "SELECT m.id FROM messages m JOIN interchanges i ON i.id = m.interchange_id"
        " WHERE i.source_name = %s",
        f"{run}.edi",
    )
    await page.evaluate(f"location.hash = '#/messages/{row['id']}'")
    await expect(page.locator("mark")).to_contain_text("UNH")
    await expect(page.get_by_text("nobody can be answered")).to_be_visible()


async def test_select_and_resend(
    page: Page, stack: Stack, partner_a: Partner, erp: httpx.AsyncClient, run: str
) -> None:
    refuse = {"refuse_numbers": [f"{run}-{n}" for n in range(3)]}
    (await erp.patch("/admin/switches", json=refuse)).raise_for_status()
    await partner_a.upload_all(orders(run, 3))
    await eventually(in_status(stack, run, DEAD=3))
    (await erp.patch("/admin/switches", json={"refuse_numbers": []})).raise_for_status()

    await page.get_by_role("link", name="Undelivered").click()
    dead = page.get_by_role("region", name="Not taken by the ERP")
    await expect(dead.get_by_role("button", name="Resend")).to_be_disabled()
    for number in (0, 1):
        await dead.get_by_label(f"Select {run}-{number}").check()
    await dead.get_by_role("button", name="Resend 2 messages").click()
    await expect(dead.get_by_role("status")).to_have_text("2 messages resent.")
    await expect(dead.get_by_text(f"{run}-0")).to_have_count(0)
    await eventually(in_status(stack, run, DELIVERED=2, DEAD=1))

    await dead.get_by_role("link", name=f"{run}-2").click()
    await expect(page.get_by_text(f"document {run}-2 is refused").first).to_be_visible()
    await page.get_by_role("button", name="Resend").click()
    track = page.get_by_role("list", name="Way through the hub")
    await expect(track.locator("[aria-current=step]")).to_contain_text("Delivered")


async def test_partner_cards(page: Page, stack: Stack, partner_a: Partner, run: str) -> None:
    await partner_a.upload_all(orders(run, 1))
    await eventually(in_status(stack, run, DELIVERED=1))
    await page.get_by_role("link", name="Partners").click()
    card = page.get_by_role("listitem").filter(has_text="Testmarkt GmbH")
    await expect(card).to_contain_text(re.compile(r"Today[\d,.]+ messages?"))
    await expect(card).to_contain_text(re.compile(r"Rejected today(None|[\d,.]+ \([\d.]+%\))"))


async def test_active_alerts_are_shown_on_every_page(page: Page, stack: Stack) -> None:
    alert = {
        "labels": {"alertname": "TestAlert", "severity": "critical"},
        "annotations": {"summary": "Raised by a test", "runbook_url": "https://hub.test/page"},
    }
    port = stack.env["ALERTMANAGER_PORT"]
    async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}/api/v2") as alertmanager:
        (await alertmanager.post("/alerts", json=[alert])).raise_for_status()
        banner = (
            page.get_by_role("alert").get_by_role("listitem").filter(has_text="Raised by a test")
        )
        try:
            link = banner.get_by_role("link", name="What to do")
            await expect(link).to_have_attribute("href", "https://hub.test/page")
        finally:
            over = alert | {"endsAt": "2020-01-01T00:00:00Z"}
            (await alertmanager.post("/alerts", json=[over])).raise_for_status()
        await expect(banner).to_have_count(0)
