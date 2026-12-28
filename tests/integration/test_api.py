"""Every endpoint, on a real database and broker."""

import hashlib
import shutil
import time
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
from aio_pika.abc import AbstractChannel
from fastapi import FastAPI
from sqlalchemy import update

from edi_core import load_directory
from hub_api.app import create_app
from hub_api.settings import ApiSettings
from hub_common import queues
from hub_common.archive import Archive
from hub_common.db import Sessions, connect
from hub_common.lifecycle import Status, change_status, record_created, record_received
from hub_common.models import DeliveryAttempt, Interchange, Message, Partner
from hub_common.settings import HubSettings
from hub_common.sftp import open_account
from hub_processor.service import Processor
from tests.integration.conftest import SftpServer, drain

ROOT = Path(__file__).parents[2]
SAMPLES = ROOT / "tests" / "samples"
KEY = {"X-API-Key": "key-for-tests"}


@pytest.fixture
async def app(settings: HubSettings, channel: AbstractChannel) -> AsyncIterator[FastAPI]:
    made = create_app(
        ApiSettings(
            **settings.model_dump(),
            dashboard_user="admin",
            dashboard_password="password-for-tests",
            api_key="key-for-tests",
            alertmanager_url="http://127.0.0.1:1",
        )
    )
    async with made.router.lifespan_context(made):
        yield made


@pytest.fixture
async def visitor(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    """Someone who isn't logged in."""
    transport = httpx.ASGITransport(app)
    async with httpx.AsyncClient(transport=transport, base_url="http://hub") as client:
        yield client


class Hub:
    """The API with a key, a partner of its own, and the processor to fill the database."""

    def __init__(
        self, client: httpx.AsyncClient, sessions: Sessions, archive: Archive,
        processor: Processor, partner: str, folder: Path,
    ) -> None:  # fmt: skip
        self.client, self.sessions, self.archive = client, sessions, archive
        self.processor, self.partner, self.folder = processor, partner, folder

    async def receive(self, data: bytes, name: str = "test.edi") -> str:
        """A file that went through intake and the processor. Returns its first message."""
        sha256 = hashlib.sha256(data).hexdigest()
        async with self.sessions.begin() as session:
            interchange = Interchange(
                id=uuid4(), partner_id=self.partner, control_reference=uuid4().hex,
                sha256=sha256, archive_path=self.archive.store(self.partner, sha256, data),
                size=len(data), source_name=name, source_modified=0,
            )  # fmt: skip
            session.add(interchange)
            await session.flush()
            message = Message(
                id=uuid4(), interchange_id=interchange.id, position=1, partner_id=self.partner
            )
            record_received(session, message, "intake")
        await self.processor.process(interchange.id)
        return str(message.id)

    async def order(self, number: str = "PO-1") -> str:
        return await self.receive(
            sample("valid/messages/orders").replace(b"PO-2026-1001", number.encode())
        )

    async def kill(self, message_id: str) -> None:
        async with self.sessions.begin() as session:
            message = await session.get_one(Message, UUID(message_id))
            session.add(DeliveryAttempt(message_id=message.id, duration_ms=5, status_code=503))
            change_status(session, message, Status.DEAD, "delivery")

    async def get(self, path: str, **params: Any) -> Any:
        response = await self.client.get(path, params=params)
        assert response.status_code == 200, response.text
        return response.json()

    async def search(self, **params: Any) -> list[str]:
        found = await self.get("/api/messages", partner=self.partner, **params)
        return [item["document_number"] for item in found["items"]]


def sample(name: str) -> bytes:
    return (SAMPLES / f"{name}.edi").read_bytes()


@pytest.fixture
async def hub(
    app: FastAPI, settings: HubSettings, sessions: Sessions, channel: AbstractChannel,
    sftp_server: SftpServer, tmp_path: Path,
) -> AsyncIterator[Hub]:  # fmt: skip
    partner = f"partner-{uuid4().hex[:8]}"
    async with sessions.begin() as session:
        session.add(Partner(id=partner, name="Test"))
    sftp_server.add_account(partner)
    folder = tmp_path / "partners" / partner
    shutil.copytree(ROOT / "mappings" / "partners" / "partner-a", folder)
    archive = Archive(settings.archive)
    processor = Processor(
        sessions, channel, archive, lambda name: open_account(sftp_server.settings, name),
        load_directory(ROOT / "specs"), tmp_path,
    )  # fmt: skip
    transport = httpx.ASGITransport(app)
    async with httpx.AsyncClient(transport=transport, base_url="http://hub", headers=KEY) as client:
        yield Hub(client, sessions, archive, processor, partner, folder)


# --- Login ----------------------------------------------------------------------------------


async def test_nothing_is_open_without_a_login(app: FastAPI, visitor: httpx.AsyncClient) -> None:
    paths = app.openapi()["paths"]
    open_to_all = {"/api/login", "/api/logout", "/health"}
    checked = 0
    for path, methods in paths.items():
        for method in methods:
            if path not in open_to_all:
                url = path.replace("{message_id}", str(uuid4()))
                response = await visitor.request(method, url, json={"ids": [str(uuid4())]})
                assert response.status_code == 401, (method, path)
                checked += 1
    assert checked >= 9


async def test_login_with_a_password(visitor: httpx.AsyncClient) -> None:
    for wrong in ({"username": "admin", "password": "x"}, {"username": "x", "password": "x"}):
        assert (await visitor.post("/api/login", json=wrong)).status_code == 401
    right = {"username": "admin", "password": "password-for-tests"}
    response = await visitor.post("/api/login", json=right)
    assert response.json() == {"name": "admin"}
    cookie = response.headers["set-cookie"].lower()
    assert "httponly" in cookie
    assert "samesite=strict" in cookie
    assert (await visitor.get("/api/me")).json() == {"name": "admin"}
    await visitor.post("/api/logout")
    assert (await visitor.get("/api/me")).status_code == 401


@pytest.mark.parametrize("cookie", ["", "x", "9999999999.", "9999999999.abc", "x.y.z"])
async def test_an_invented_session_is_refused(visitor: httpx.AsyncClient, cookie: str) -> None:
    headers = {"Cookie": f"hub_session={cookie}"}
    assert (await visitor.get("/api/me", headers=headers)).status_code == 401


async def test_an_old_session_is_refused(visitor: httpx.AsyncClient, app: FastAPI) -> None:
    from hub_api.auth import _sign

    past = str(int((datetime.now(UTC) - timedelta(minutes=1)).timestamp()))
    headers = {"Cookie": f"hub_session={past}.{_sign(past, app.state.settings)}"}
    assert (await visitor.get("/api/me", headers=headers)).status_code == 401


async def test_a_wrong_key_is_refused(visitor: httpx.AsyncClient) -> None:
    assert (await visitor.get("/api/me", headers={"X-API-Key": "no"})).status_code == 401
    assert (await visitor.get("/api/me", headers=KEY)).json() == {"name": "api-key"}


# --- Reading --------------------------------------------------------------------------------


async def test_search(hub: Hub) -> None:
    for number in ("PO-1", "PO-2", "XY_3"):
        await hub.order(number)
    await hub.receive(sample("invalid/structure/letters-in-number"))
    await hub.receive(sample("valid/messages/invoic"))
    assert await hub.search() == ["RE-2027-0815", "PO-2026-1001", "XY_3", "PO-2", "PO-1"]
    assert await hub.search(type="orders") == ["PO-2026-1001", "XY_3", "PO-2", "PO-1"]
    assert await hub.search(status="REJECTED") == ["PO-2026-1001"]
    assert len(await hub.search(status=["REJECTED", "MAPPED"])) == 5
    assert await hub.search(number="po-2") == ["RE-2027-0815", "PO-2026-1001", "PO-2"]
    assert await hub.search(number="_") == ["XY_3"], "_ must not mean any character"
    assert await hub.search(limit=2, offset=1) == ["PO-2026-1001", "XY_3"]
    assert (await hub.get("/api/messages", partner=hub.partner, limit=1))["total"] == 5
    now = datetime.now(UTC)
    assert await hub.search(since=(now + timedelta(minutes=1)).isoformat()) == []
    assert len(await hub.search(until=(now + timedelta(minutes=1)).isoformat())) == 5
    assert (await hub.get("/api/messages", partner="nobody")) == {"items": [], "total": 0}


@pytest.mark.parametrize("wrong", [{"limit": 0}, {"status": "LOST"}, {"since": "2026-01-01T00:00"}])
async def test_wrong_filters_are_refused(hub: Hub, wrong: dict[str, Any]) -> None:
    assert (await hub.client.get("/api/messages", params=wrong)).status_code == 422


async def test_one_message(hub: Hub) -> None:
    message_id = await hub.order("PO-77")
    found = await hub.get(f"/api/messages/{message_id}")
    assert found["document_number"] == "PO-77"
    assert found["document"]["lines"][1]["sku"] == "BUTTER-250G"
    assert [event["to_status"] for event in found["events"]] == ["RECEIVED", "VALIDATED", "MAPPED"]
    assert found["acknowledgement"]["accepted"] is True
    assert "UCI+" in found["acknowledgement"]["content"]
    assert found["file"]["source_name"] == "test.edi"
    assert found["attempts"] == []
    assert found["duplicate_of"] is None
    await hub.kill(message_id)
    found = await hub.get(f"/api/messages/{message_id}")
    assert [attempt["status_code"] for attempt in found["attempts"]] == [503]


async def test_the_failing_value_can_be_found_in_the_content(hub: Hub) -> None:
    message_id = await hub.receive(sample("invalid/structure/letters-in-number"))
    (issue,) = (await hub.get(f"/api/messages/{message_id}"))["issues"]
    content = await hub.get(f"/api/messages/{message_id}/content")
    (segment,) = [s for s in content["segments"] if s["number"] == issue["segment"]]
    assert (segment["tag"], segment["name"]) == ("QTY", "Quantity")
    value = segment["elements"][issue["element"] - 1][issue["component"] - 1]
    assert (value["raw"], value["name"]) == ("5OO", "Quantity")
    assert segment["elements"][0][0]["meaning"] == "Ordered quantity"


async def test_content_shows_only_the_own_message_of_a_large_file(hub: Hub) -> None:
    data = sample("valid/messages/orders")
    start, end = data.index(b"UNH+"), data.index(b"UNZ+")
    second = data[start:end].replace(b"UNH+1+", b"UNH+2+").replace(b"UNT+22+1", b"UNT+22+2")
    second = second.replace(b"PO-2026-1001", b"PO?+2")
    first_id = await hub.receive(data[:end] + second + data[end:].replace(b"UNZ+1", b"UNZ+2"))
    file = (await hub.get(f"/api/messages/{first_id}"))["file"]
    found = await hub.get("/api/messages", partner=hub.partner, number="PO+2")
    content = await hub.get(f"/api/messages/{found['items'][0]['id']}/content")
    assert [s["tag"] for s in content["segments"]].count("UNH") == 1
    assert content["segments"][0]["tag"] == "UNB"
    assert content["segments"][-1]["tag"] == "UNZ"
    (bgm,) = [s for s in content["segments"] if s["tag"] == "BGM"]
    assert bgm["elements"][1][0]["raw"] == "PO?+2"
    assert file["source_name"] == "test.edi"


async def test_a_file_that_cannot_be_parsed_is_shown_as_text(hub: Hub) -> None:
    data = sample("invalid/envelope/interchange-header-missing")
    message_id = await hub.receive(data)
    content = await hub.get(f"/api/messages/{message_id}/content")
    assert content["segments"] == []
    assert content["text"].encode("latin-1") == data


async def test_the_original_file_is_unchanged(hub: Hub) -> None:
    data = sample("valid/messages/orders")
    message_id = await hub.receive(data)
    response = await hub.client.get(f"/api/messages/{message_id}/file")
    assert response.content == data
    assert "attachment" in response.headers["content-disposition"]


@pytest.mark.parametrize("path", ["", "/content", "/file"])
async def test_an_unknown_message_is_not_found(hub: Hub, path: str) -> None:
    assert (await hub.client.get(f"/api/messages/{uuid4()}{path}")).status_code == 404
    assert (await hub.client.get(f"/api/messages/nonsense{path}")).status_code == 422


# --- Actions --------------------------------------------------------------------------------


async def test_resend(hub: Hub, channel: AbstractChannel) -> None:
    dead, alive = await hub.order("PO-1"), await hub.order("PO-2")
    await hub.kill(dead)
    await drain(channel, queues.MAPPED)
    unknown = str(uuid4())
    body = {"ids": [dead, alive, unknown, dead]}
    result = (await hub.client.post("/api/messages/resend", json=body)).json()
    assert result == {
        "done": [dead],
        "skipped": [
            {"id": alive, "reason": "it is MAPPED, not DEAD"},
            {"id": unknown, "reason": "there is no such message"},
        ],
    }
    found = await hub.get(f"/api/messages/{dead}")
    assert found["status"] == "MAPPED"
    assert found["events"][-1]["detail"] == {"by": "api-key"}
    (entry,) = await drain(channel, queues.MAPPED)
    async with hub.sessions() as session:
        version = (await session.get_one(Message, UUID(dead))).version
    assert entry == {"message_id": dead, "version": str(version)}


async def test_reprocess_after_the_mapping_was_corrected(
    hub: Hub, channel: AbstractChannel
) -> None:
    table = hub.folder / "products.csv"
    good = table.read_text()
    table.write_text("gtin,sku\n")
    message_id = await hub.order()
    assert (await hub.get(f"/api/messages/{message_id}"))["status"] == "FAILED"
    table.write_text(good)
    result = await hub.client.post("/api/messages/reprocess", json={"ids": [message_id]})
    assert result.json()["done"] == [message_id]
    (entry,) = await drain(channel, queues.RECEIVED)
    await hub.processor.process(UUID(entry["interchange_id"]))
    assert (await hub.get(f"/api/messages/{message_id}"))["status"] == "MAPPED"


async def test_reprocess_after_the_rules_were_corrected(hub: Hub, channel: AbstractChannel) -> None:
    """This file was never checked, so it must not skip the check now."""
    rules = hub.folder / "rules.yaml"
    good = rules.read_text()
    rules.write_text("rules: [")
    message_id = await hub.receive(sample("invalid/business/order-line-total"))
    assert (await hub.get(f"/api/messages/{message_id}"))["status"] == "FAILED"
    rules.write_text(good)
    result = await hub.client.post("/api/messages/reprocess", json={"ids": [message_id]})
    assert result.json()["done"] == [message_id]
    assert (await hub.get(f"/api/messages/{message_id}"))["status"] == "RECEIVED"
    (entry,) = await drain(channel, queues.RECEIVED)
    await hub.processor.process(UUID(entry["interchange_id"]))
    assert (await hub.get(f"/api/messages/{message_id}"))["status"] == "REJECTED"


async def test_if_the_queue_is_away_nothing_changes(
    hub: Hub, monkeypatch: pytest.MonkeyPatch
) -> None:
    message_id = await hub.order()
    await hub.kill(message_id)

    async def broken(*_: object) -> None:
        raise ConnectionError("no broker")

    monkeypatch.setattr(queues, "publish", broken)
    with pytest.raises(ConnectionError):
        await hub.client.post("/api/messages/resend", json={"ids": [message_id]})
    assert (await hub.get(f"/api/messages/{message_id}"))["status"] == "DEAD"


@pytest.mark.parametrize("ids", [[], ["x"], [str(uuid4())] * 1001])
async def test_wrong_selections_are_refused(hub: Hub, ids: list[str]) -> None:
    assert (await hub.client.post("/api/messages/resend", json={"ids": ids})).status_code == 422


# --- Overview and machines ------------------------------------------------------------------


async def test_partner_health(hub: Hub) -> None:
    dead = await hub.order("PO-1")
    await hub.kill(dead)
    await hub.receive(sample("invalid/structure/letters-in-number"))
    (own,) = [p for p in await hub.get("/api/partners") if p["id"] == hub.partner]
    assert (own["messages"], own["rejected"], own["open_dead"], own["open_failed"]) == (2, 1, 1, 0)
    assert own["last_message_at"] is not None
    later = (datetime.now(UTC) + timedelta(minutes=1)).isoformat()
    (own,) = [p for p in await hub.get("/api/partners", since=later) if p["id"] == hub.partner]
    assert (own["messages"], own["rejected"], own["open_dead"]) == (0, 0, 1)


async def test_alerts(hub: Hub, app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    assert await hub.get("/api/alerts") == {"reachable": False, "alerts": []}

    def answer(request: httpx.Request) -> httpx.Response:
        alert = {
            "labels": {"alertname": "DeadMessages", "severity": "critical"},
            "annotations": {"summary": "3 messages are dead", "runbook_url": "https://hub/page"},
            "startsAt": "2026-12-26T10:00:00Z",
            "status": {"state": "active"},
        }
        silenced = alert | {"status": {"state": "suppressed"}}
        odd = alert | {"annotations": {"summary": "odd", "runbook_url": "javascript:alert(1)"}}
        return httpx.Response(200, json=[alert, silenced, odd])

    fake = httpx.AsyncClient(transport=httpx.MockTransport(answer), base_url="http://alerts")
    services = app.state.services
    monkeypatch.setattr(app.state, "services", type(services)(
        services.sessions, services.archive, services.directory, services.actions, fake
    ))  # fmt: skip
    found = await hub.get("/api/alerts")
    assert found["reachable"] is True
    assert [(a["severity"], a["summary"], a["runbook_url"]) for a in found["alerts"]] == [
        ("critical", "3 messages are dead", "https://hub/page"),
        ("critical", "odd", None),
    ]


async def ours(hub: Hub, order: str, *statuses: Status, minutes: int = 0) -> str:
    """An order response to this order that went through these statuses, some minutes ago."""
    data = sample("valid/messages/orders")
    async with hub.sessions.begin() as session:
        interchange = Interchange(
            id=uuid4(), partner_id=hub.partner, direction="out", control_reference=uuid4().hex,
            sha256=uuid4().hex, archive_path=hub.archive.store(hub.partner, uuid4().hex, data),
            size=len(data), source_name="ORDRSP_1.edi", source_modified=0,
        )  # fmt: skip
        session.add(interchange)
        await session.flush()
        message = Message(
            id=uuid4(), interchange_id=interchange.id, position=1, partner_id=hub.partner,
            message_type="ORDRSP", document_number="OR-1", order_number="PO-1", answers=UUID(order),
        )  # fmt: skip
        record_created(session, message, "outbound")
        for status in statuses:
            await session.flush()
            change_status(session, message, status, "outbound")
        await session.flush()
        past = datetime.now(UTC) - timedelta(minutes=minutes)
        await session.execute(
            update(Message).where(Message.id == message.id).values(updated_at=past)
        )
    return str(message.id)


CHECKED, SENT, REFUSED = Status.VALIDATED, Status.SENT, Status.REJECTED


async def test_a_message_from_us_and_its_order_point_at_each_other(hub: Hub) -> None:
    order = await hub.order("PO-1")
    answer = await ours(hub, order, CHECKED, SENT)
    found = await hub.get(f"/api/messages/{answer}")
    assert (found["direction"], found["status"]) == ("out", "SENT")
    assert [(one["id"], one["message_type"]) for one in found["related"]] == [(order, "ORDERS")]
    (other,) = (await hub.get(f"/api/messages/{order}"))["related"]
    assert (other["id"], other["document_number"], other["status"]) == (answer, "OR-1", "SENT")
    assert await hub.search(direction="out") == ["OR-1"]
    assert await hub.search(direction="in") == ["PO-1"]


async def test_a_message_from_us_may_have_no_file_yet(hub: Hub) -> None:
    answer = await ours(hub, await hub.order())
    async with hub.sessions.begin() as session:
        message = await session.get_one(Message, UUID(answer))
        file = await session.get_one(Interchange, message.interchange_id)
        file.archive_path = ""
    assert (await hub.client.get(f"/api/messages/{answer}/content")).status_code == 404
    assert (await hub.client.get(f"/api/messages/{answer}/file")).status_code == 404


@pytest.mark.parametrize(
    ("action", "before", "after"),
    [
        ("resend", [CHECKED, SENT], "VALIDATED"),
        ("resend", [CHECKED], None),
        ("resend", [CHECKED, SENT, Status.ACKNOWLEDGED], None),
        ("reprocess", [Status.FAILED], "CREATED"),
        ("reprocess", [CHECKED, SENT, REFUSED], "CREATED"),
        ("reprocess", [CHECKED, SENT], None),
    ],
)
async def test_actions_on_messages_from_us(
    hub: Hub, channel: AbstractChannel, action: str, before: list[Status], after: str | None
) -> None:
    answer = await ours(hub, await hub.order(), *before)
    await drain(channel, queues.MAPPED)
    result = await hub.client.post(f"/api/messages/{action}", json={"ids": [answer]})
    assert result.json()["done"] == ([answer] if after else [])
    found = await hub.get(f"/api/messages/{answer}")
    assert found["status"] == (after or before[-1])
    if after:
        assert found["events"][-1]["detail"] == {"by": "api-key"}
    else:
        assert result.json()["skipped"][0]["reason"].startswith(f"it is {before[-1]}, not ")
    # The outbound service looks by itself. The other services must not get to see it.
    assert await drain(channel, queues.MAPPED) == await drain(channel, queues.RECEIVED) == []


async def test_messages_from_us_are_not_the_partners(hub: Hub) -> None:
    order = await hub.order()
    for last in ([], [REFUSED], [Status.ACKNOWLEDGED]):
        await ours(hub, order, CHECKED, SENT, *last)
    (own,) = [p for p in await hub.get("/api/partners") if p["id"] == hub.partner]
    assert (own["messages"], own["rejected"], own["unconfirmed"]) == (1, 0, 2)


async def test_metrics_about_messages_from_us(hub: Hub, visitor: httpx.AsyncClient) -> None:
    label = f'{{partner="{hub.partner}"}}'
    since = f"hub_outbound_waiting_since_timestamp_seconds{label}"
    order = await hub.order()
    found = samples(await visitor.get("/metrics"))
    assert since not in found
    assert found[f"hub_outbound_refused{label}"] == 0
    await ours(hub, order, CHECKED, SENT, minutes=30)
    await ours(hub, order, minutes=20)  # it never got to the outbox, which is no better
    await ours(hub, order, CHECKED, SENT, Status.ACKNOWLEDGED, minutes=90)
    await ours(hub, order, CHECKED, SENT, REFUSED, minutes=90)
    found = samples(await visitor.get("/metrics"))
    assert abs(time.time() - 30 * 60 - found[since]) < 10
    assert found[f"hub_outbound_refused{label}"] == 1
    assert found[f'hub_open_messages{{partner="{hub.partner}",status="SENT"}}'] == 1


async def test_health_and_metrics(hub: Hub, visitor: httpx.AsyncClient) -> None:
    before = time.time()
    await hub.kill(await hub.order())
    assert (await visitor.get("/health")).json() == {"status": "ok"}
    found = samples(await visitor.get("/metrics"))
    assert found[f'hub_open_messages{{partner="{hub.partner}",status="DEAD"}}'] == 1
    assert found[f'hub_open_messages{{partner="{hub.partner}",status="FAILED"}}'] == 0
    last = found[f'hub_partner_last_message_timestamp_seconds{{partner="{hub.partner}"}}']
    assert before - 5 < last < time.time() + 5
    assert found["hub_database_up"] == 1


async def test_without_a_database_the_metrics_say_so(
    app: FastAPI, visitor: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Numbers from before the trouble would look like the truth."""
    services = app.state.services
    engine, away = connect("postgresql+asyncpg://nobody:none@127.0.0.1:1/none")
    monkeypatch.setattr(app.state, "services", type(services)(
        away, services.archive, services.directory, services.actions, services.alertmanager
    ))  # fmt: skip
    found = samples(await visitor.get("/metrics"))
    assert found["hub_database_up"] == 0
    stale = ("hub_open", "hub_partner", "hub_outbound_waiting", "hub_outbound_refused")
    assert not [name for name in found if name.startswith(stale)]
    await engine.dispose()


def samples(response: httpx.Response) -> dict[str, float]:
    assert response.status_code == 200
    lines = [line for line in response.text.splitlines() if not line.startswith("#")]
    return {name: float(value) for name, value in (line.rsplit(" ", 1) for line in lines)}
