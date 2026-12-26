"""A pretend ERP with switches to make it fail, for tests and demonstrations.

It takes documents like a real one: POST /documents with an Idempotency-Key. The switches under
/admin make it slow, unreliable, or unavailable, or let it refuse one document.

It answers every order, usually with yes. The answers wait at GET /order-responses until the hub
confirms that it has them, with POST /order-responses/taken.
"""

import asyncio
import os
import random
from datetime import date
from pathlib import Path
from typing import Annotated, Any

from fastapi import FastAPI, Header, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator

from hub_erp_mock.answers import Decision, answer_order
from hub_erp_mock.store import KeyReused, Store


class Switches(BaseModel):
    model_config = ConfigDict(extra="forbid")

    failure_rate: float = Field(default=0, ge=0, le=1)
    """Share of requests that fail. Half of these fail after the document was stored, like a
    connection that breaks before the answer arrives. Only the key prevents a duplicate then."""
    latency_ms: int = Field(default=0, ge=0, le=60_000)
    outage: bool = False
    refuse_numbers: list[str] = []
    """Document numbers that are answered with 422, as if the ERP didn't accept their content."""
    decisions: dict[str, Decision] = {}
    """Order numbers and what to answer: accepted, changed or rejected."""
    share_changed: float = Field(default=0, ge=0, le=1)
    share_rejected: float = Field(default=0, ge=0, le=1)
    """What part of the other orders is changed or rejected, by chance. The rest is accepted."""

    @model_validator(mode="after")
    def _shares_fit(self) -> "Switches":
        if self.share_changed + self.share_rejected > 1:
            raise ValueError("share_changed and share_rejected together must not exceed 1")
        return self


class Taken(BaseModel):
    ids: list[str] = Field(max_length=1000)


class Document(BaseModel):
    """Only what the ERP needs to file it. The rest is kept as it is."""

    model_config = ConfigDict(extra="allow")

    document_type: str
    number: str


def create_app(store: Store, chance: random.Random | None = None) -> FastAPI:
    app = FastAPI(title="Mock ERP")
    dice = chance or random.Random()
    state = {"switches": Switches()}

    def decide(number: str) -> Decision:
        switches = state["switches"]
        if number in switches.decisions:
            return switches.decisions[number]
        roll = dice.random()
        if roll < switches.share_rejected:
            return "rejected"
        return "changed" if roll < switches.share_rejected + switches.share_changed else "accepted"

    @app.post("/documents", status_code=201)
    async def receive(
        document: Document,
        response: Response,
        idempotency_key: Annotated[str, Header(min_length=1, max_length=200)],
    ) -> dict[str, Any]:
        switches = state["switches"]
        await asyncio.sleep(switches.latency_ms / 1000)
        if switches.outage:
            raise HTTPException(503, "the ERP is down (switch: outage)")
        if document.number in switches.refuse_numbers:
            raise HTTPException(422, f"document {document.number} is refused")
        roll = dice.random()
        if roll < switches.failure_rate / 2:
            raise HTTPException(503, "failed before storing (switch: failure_rate)")
        content = document.model_dump()
        answer = None
        if document.document_type == "order":
            answer = answer_order(content, decide(document.number), date.today())
        try:
            stored = store.add(idempotency_key, content, answer)
        except KeyReused:
            raise HTTPException(422, "this key was used for another document") from None
        if roll < switches.failure_rate:
            raise HTTPException(500, "failed after storing (switch: failure_rate)")
        if not stored.is_new:
            response.status_code = 200
        return {"id": stored.id, "new": stored.is_new}

    @app.get("/documents")
    def documents(number: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        return store.find(number, limit)

    @app.get("/documents/numbers")
    def numbers(part: str) -> list[dict[str, Any]]:
        """Which numbers hold this text, and how often each is there. More than once is a fault."""
        return store.numbers(part)

    @app.get("/documents/count")
    def count() -> dict[str, int]:
        return {"documents": store.count()}

    @app.get("/order-responses")
    def order_responses(limit: int = 100) -> list[dict[str, Any]]:
        if state["switches"].outage:
            raise HTTPException(503, "the ERP is down (switch: outage)")
        return store.waiting_answers(limit)

    @app.post("/order-responses/taken", status_code=204)
    def taken(answers: Taken) -> None:
        store.mark_taken(answers.ids)

    @app.get("/admin/switches")
    def switches() -> Switches:
        return state["switches"]

    @app.patch("/admin/switches")
    def change(changes: dict[str, Any]) -> Switches:
        """Change some switches. The others stay as they are."""
        try:
            state["switches"] = Switches.model_validate(
                state["switches"].model_dump() | changes, strict=True
            )
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        return state["switches"]

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    return app


def app() -> FastAPI:
    """For uvicorn: `uvicorn --factory hub_erp_mock.app:app`."""
    return create_app(Store(Path(os.environ.get("ERP_DATA", "erp.sqlite"))))
