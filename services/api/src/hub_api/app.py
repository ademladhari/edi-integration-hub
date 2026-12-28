"""The API behind the dashboard, also usable by scripts. Its own documentation is at /docs."""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.staticfiles import StaticFiles
from prometheus_client import CONTENT_TYPE_LATEST, REGISTRY, Gauge, generate_latest
from pydantic import AwareDatetime, BaseModel
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from edi_core import Directory, load_directory
from hub_api import auth, queries
from hub_api.actions import Actions, Outcome, Selection
from hub_api.content import Content, read_content
from hub_api.settings import ApiSettings
from hub_common import queues
from hub_common.archive import Archive
from hub_common.db import Sessions, connect
from hub_common.lifecycle import Status
from hub_common.models import Interchange, Message
from hub_common.worker import configure_logging

OPEN = Gauge("hub_open_messages", "Messages in a status that isn't an end", ["partner", "status"])
LAST_MESSAGE = Gauge(
    "hub_partner_last_message_timestamp_seconds",
    "When a partner last sent something. If never: when the hub got to know them",
    ["partner"],
)
WAITING_SINCE = Gauge(
    "hub_outbound_waiting_since_timestamp_seconds",
    "Since when the oldest message to a partner hasn't been confirmed. Missing if there is none",
    ["partner"],
)
REFUSED = Gauge(
    "hub_outbound_refused", "Messages that a partner refused and nobody has corrected", ["partner"]
)
DATABASE_UP = Gauge("hub_database_up", "Whether the API reaches the database: 1 or 0")


log = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class Services:
    """What the endpoints work with. Made when the API starts."""

    sessions: Sessions
    archive: Archive
    directory: Directory
    actions: Actions
    alertmanager: httpx.AsyncClient


def _services(request: Request) -> Services:
    services: Services = request.app.state.services
    return services


Needs = Annotated[Services, Depends(_services)]

router = APIRouter(prefix="/api", dependencies=[Depends(auth.current_user)])


# --- Messages -------------------------------------------------------------------------------


@router.get("/messages", tags=["messages"])
async def search_messages(
    services: Needs,
    partner: str | None = None,
    type: Annotated[str | None, Query(description="such as ORDERS")] = None,
    status: Annotated[list[Status] | None, Query()] = None,
    since: Annotated[AwareDatetime | None, Query(description="received at or after")] = None,
    until: Annotated[AwareDatetime | None, Query(description="received before")] = None,
    number: Annotated[
        str | None, Query(max_length=100, description="part of a document or order number")
    ] = None,
    direction: Annotated[
        Literal["in", "out"] | None, Query(description="in: from the partner, out: from us")
    ] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 50,
    offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
) -> queries.Page:
    where = queries.conditions(partner, type, status, since, until, number, direction)
    async with services.sessions() as session:
        return await queries.search(session, where, limit, offset)


@router.get("/messages/{message_id}", tags=["messages"])
async def get_message(services: Needs, message_id: UUID) -> queries.MessageDetail:
    """Everything about one message: history, errors, JSON, answer and delivery attempts."""
    async with services.sessions() as session:
        found = await queries.detail(session, message_id)
    if found is None:
        raise HTTPException(404, "there is no such message")
    return found


async def _raw(services: Services, message_id: UUID) -> tuple[Message, Interchange, bytes]:
    async with services.sessions() as session:
        row = (
            await session.execute(
                select(Message, Interchange).join(Interchange).where(Message.id == message_id)
            )
        ).one_or_none()
    if row is None:
        raise HTTPException(404, "there is no such message")
    message, interchange = row
    if not interchange.archive_path:
        raise HTTPException(404, "there is no file yet")
    data = await asyncio.to_thread(services.archive.read, interchange.archive_path)
    return message, interchange, data


@router.get("/messages/{message_id}/content", tags=["messages"])
async def get_content(services: Needs, message_id: UUID) -> Content:
    """The original message, segment by segment, with the official name of every value."""
    message, _, data = await _raw(services, message_id)
    return await asyncio.to_thread(read_content, data, message.position, services.directory)


@router.get("/messages/{message_id}/file", tags=["messages"])
async def download_file(services: Needs, message_id: UUID) -> Response:
    """The file exactly as it was received or sent."""
    _, interchange, data = await _raw(services, message_id)
    return Response(
        data,
        media_type="application/octet-stream",
        headers={"Content-Disposition": f'attachment; filename="{interchange.id}.edi"'},
    )


# --- Actions --------------------------------------------------------------------------------


@router.post("/messages/resend", tags=["actions"])
async def resend(services: Needs, selection: Selection, user: auth.LoggedIn) -> Outcome:
    """Deliver DEAD messages to the ERP again, or put our own SENT ones in the outbox again."""
    return await services.actions.resend(selection.ids, user.name)


@router.post("/messages/reprocess", tags=["actions"])
async def reprocess(services: Needs, selection: Selection, user: auth.LoggedIn) -> Outcome:
    """Map FAILED messages again, after the mapping was corrected. For messages from us, also
    those that the partner REJECTED."""
    return await services.actions.reprocess(selection.ids, user.name)


# --- Overview -------------------------------------------------------------------------------


@router.get("/partners", tags=["overview"])
async def partners(
    services: Needs,
    since: Annotated[
        AwareDatetime | None, Query(description="count messages from here, by default 24 hours")
    ] = None,
) -> list[queries.PartnerHealth]:
    start = since or datetime.now(UTC) - timedelta(hours=24)
    async with services.sessions() as session:
        return await queries.partner_health(session, start)


class Alert(BaseModel):
    name: str
    severity: str
    summary: str
    runbook_url: str | None
    """The page that says what to do."""
    since: datetime


class Alerts(BaseModel):
    reachable: bool
    """False if Alertmanager doesn't answer: then no alerts doesn't mean that all is well."""
    alerts: list[Alert] = []


@router.get("/alerts", tags=["overview"])
async def alerts(services: Needs) -> Alerts:
    """What Alertmanager is raising right now."""
    try:
        response = await services.alertmanager.get("/api/v2/alerts", params={"active": "true"})
        response.raise_for_status()
        found: list[dict[str, Any]] = response.json()
    except (httpx.HTTPError, ValueError):
        return Alerts(reachable=False)
    return Alerts(
        reachable=True,
        alerts=[
            Alert(
                name=alert["labels"].get("alertname", "alert"),
                severity=alert["labels"].get("severity", "warning"),
                summary=alert["annotations"].get("summary", ""),
                runbook_url=_web_address(alert["annotations"].get("runbook_url", "")),
                since=alert["startsAt"],
            )
            for alert in found
            if alert["status"]["state"] == "active"
        ],
    )


def _web_address(text: str) -> str | None:
    """It becomes a link on the dashboard, so nothing but a web address may get through."""
    return text if text.startswith(("https://", "http://")) else None


# --- For machines ---------------------------------------------------------------------------

technical = APIRouter(tags=["technical"])


@technical.get("/health")
async def health(services: Needs) -> dict[str, str]:
    async with services.sessions() as session:
        await session.execute(select(1))
    return {"status": "ok"}


@technical.get("/metrics", include_in_schema=False)
async def metrics(services: Needs) -> Response:
    """Always answers. Without a database, it says so and leaves out what it can't know."""
    waiting: dict[tuple[str, str], int] = {}
    last: dict[str, datetime] = {}
    unconfirmed: dict[str, datetime] = {}
    refused: dict[str, int] = {}
    try:
        async with asyncio.timeout(5), services.sessions() as session:
            waiting = await queries.open_messages(session)
            last = await queries.last_messages(session)
            unconfirmed = await queries.oldest_unconfirmed(session)
            refused = await queries.refused_by_partners(session)
    except (SQLAlchemyError, OSError, TimeoutError):
        log.warning("no metrics from the database", exc_info=True)
        DATABASE_UP.set(0)
    else:
        DATABASE_UP.set(1)
    OPEN.clear()
    for (partner, status), count in waiting.items():
        OPEN.labels(partner, status).set(count)
    LAST_MESSAGE.clear()
    for partner, at in last.items():
        LAST_MESSAGE.labels(partner).set(at.timestamp())
    WAITING_SINCE.clear()
    for partner, at in unconfirmed.items():
        WAITING_SINCE.labels(partner).set(at.timestamp())
    REFUSED.clear()
    for partner, count in refused.items():
        REFUSED.labels(partner).set(count)
    return Response(generate_latest(REGISTRY), media_type=CONTENT_TYPE_LATEST)


# --- Start ----------------------------------------------------------------------------------


def create_app(settings: ApiSettings) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine, sessions = connect(settings.database_url)
        connection = await queues.connect(settings.broker_url)
        channel = await connection.channel(publisher_confirms=True)
        await queues.declare(channel, settings)
        async with httpx.AsyncClient(base_url=settings.alertmanager_url, timeout=3) as client:
            app.state.services = Services(
                sessions,
                Archive(settings.archive),
                load_directory(settings.specs),
                Actions(sessions, channel),
                client,
            )
            yield
        await connection.close()
        await engine.dispose()

    app = FastAPI(title="EDI hub", version="1", lifespan=lifespan)
    app.state.settings = settings
    app.include_router(auth.router)
    app.include_router(router)
    app.include_router(technical)
    if settings.dashboard:
        app.mount("/", StaticFiles(directory=settings.dashboard, html=True))
    return app


def app() -> FastAPI:
    """For uvicorn: `uvicorn --factory hub_api.app:app`."""
    configure_logging()
    return create_app(ApiSettings())
