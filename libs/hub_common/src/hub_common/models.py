"""The database tables.

A file from a partner is one interchange, and it holds one or more messages. The file's facts
(hash, reference, where it is archived) belong to the interchange; the status belongs to each
message, because one bad order must not stop the other ones in the same file.
"""

from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    MetaData,
    Sequence,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSON, JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

STATUSES = (
    *("RECEIVED", "DUPLICATE", "REJECTED", "VALIDATED"),
    *("FAILED", "MAPPED", "DELIVERED", "DEAD", "MATCHED"),
    *("CREATED", "SENT", "ACKNOWLEDGED"),
)


class Base(DeclarativeBase):
    metadata = MetaData(
        naming_convention={
            "ix": "ix_%(table_name)s_%(column_0_N_name)s",
            "uq": "uq_%(table_name)s_%(column_0_N_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_N_name)s",
            "pk": "pk_%(table_name)s",
        }
    )
    type_annotation_map = {  # noqa: RUF012 (SQLAlchemy reads this as a class setting)
        datetime: DateTime(timezone=True),
        str: Text,
        dict[str, Any]: JSONB,
        list[dict[str, Any]]: JSONB,
    }


# Numbers for the control references of files that the hub sends.
control_references = Sequence("control_references", metadata=Base.metadata)


class Partner(Base):
    """A trading partner, copied from its folder in mappings/partners."""

    __tablename__ = "partners"

    id: Mapped[str] = mapped_column(primary_key=True)
    name: Mapped[str]
    active: Mapped[bool] = mapped_column(server_default=text("true"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class Interchange(Base):
    """One file, received from or sent to a partner."""

    __tablename__ = "interchanges"
    __table_args__ = (
        # A second copy of a file can only be stored as a duplicate of the first.
        Index(
            "uq_interchanges_original",
            "partner_id",
            "direction",
            "control_reference",
            "sha256",
            unique=True,
            postgresql_where=text("duplicate_of IS NULL"),
        ),
        # Intake and the processor ask these for every file. Both indexes stay small, because they
        # leave out nearly all rows.
        Index(
            "ix_interchanges_uncollected",
            "partner_id",
            "sha256",
            postgresql_where=text("collected_at IS NULL"),
        ),
        Index(None, "duplicate_of", postgresql_where=text("duplicate_of IS NOT NULL")),
        CheckConstraint("direction IN ('in', 'out')", name="direction"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    partner_id: Mapped[str] = mapped_column(ForeignKey("partners.id"))
    direction: Mapped[str] = mapped_column(server_default="in")
    control_reference: Mapped[str]
    """Element 0020 of UNB. Empty if the file has no readable header."""
    sha256: Mapped[str]
    archive_path: Mapped[str]
    size: Mapped[int]
    source_name: Mapped[str]
    """The file's name on the partner's side."""
    source_modified: Mapped[int] = mapped_column(BigInteger)
    """When the file was changed there, in seconds since 1970."""
    duplicate_of: Mapped[UUID | None] = mapped_column(ForeignKey("interchanges.id"))
    received_at: Mapped[datetime] = mapped_column(server_default=func.now(), index=True)
    collected_at: Mapped[datetime | None]
    """When it was moved out of the partner's inbox. Until then, intake may see it again."""

    messages: Mapped[list["Message"]] = relationship(
        back_populates="interchange", order_by="Message.position", lazy="raise"
    )
    acknowledgement: Mapped["Acknowledgement | None"] = relationship(
        back_populates="interchange", lazy="raise"
    )


class Message(Base):
    """One order, despatch advice, invoice and so on."""

    __tablename__ = "messages"
    __table_args__ = (
        UniqueConstraint("interchange_id", "position"),
        CheckConstraint(f"status IN {STATUSES}", name="status"),
        Index(None, "status", "updated_at"),
        Index(None, "partner_id", "created_at"),
        # For the newest message from each partner, which the metrics ask for every few seconds.
        Index(None, "partner_id", "direction", "created_at"),
        Index(None, "partner_id", "order_number"),
        Index(None, "document_number"),
        Index(None, "despatched_orders", postgresql_using="gin"),
        Index(None, "answers"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    interchange_id: Mapped[UUID] = mapped_column(ForeignKey("interchanges.id"))
    position: Mapped[int]
    """Place in the file, counting from 1."""
    partner_id: Mapped[str] = mapped_column(ForeignKey("partners.id"))
    direction: Mapped[str] = mapped_column(server_default="in")
    message_type: Mapped[str] = mapped_column(server_default="")
    reference: Mapped[str] = mapped_column(server_default="")
    """Element 0062 of UNH."""
    document_number: Mapped[str] = mapped_column(server_default="")
    order_number: Mapped[str] = mapped_column(server_default="")
    """The order that this message is or belongs to."""
    despatched_orders: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=text("'{}'"))
    """Every order that a despatch advice takes goods from. Its lines may name different ones."""
    answers: Mapped[UUID | None] = mapped_column(ForeignKey("messages.id"))
    """The message that this one answers: a response its order, a partner's CONTRL our response."""
    status: Mapped[str]
    issues: Mapped[list[dict[str, Any]]] = mapped_column(server_default=text("'[]'"))
    document: Mapped[dict[str, Any] | None] = mapped_column(JSON(none_as_null=True))
    """The JSON for the ERP, or from the ERP if we send the message. JSON and not JSONB, which
    would put the fields in another order."""
    version: Mapped[int] = mapped_column()
    """Goes up with every change, so that two services can't overwrite each other."""
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), index=True)
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    interchange: Mapped[Interchange] = relationship(back_populates="messages", lazy="raise")

    __mapper_args__ = {"version_id_col": version}  # noqa: RUF012


class MessageEvent(Base):
    """One entry in the history of a message."""

    __tablename__ = "message_events"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    message_id: Mapped[UUID] = mapped_column(ForeignKey("messages.id"), index=True)
    at: Mapped[datetime] = mapped_column(server_default=func.clock_timestamp())
    from_status: Mapped[str | None]
    to_status: Mapped[str]
    service: Mapped[str]
    detail: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'"))


class DeliveryAttempt(Base):
    """One try to hand a message to the ERP."""

    __tablename__ = "delivery_attempts"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    message_id: Mapped[UUID] = mapped_column(ForeignKey("messages.id"), index=True)
    at: Mapped[datetime] = mapped_column(server_default=func.clock_timestamp())
    duration_ms: Mapped[int]
    status_code: Mapped[int | None]
    """The ERP's answer. Empty if there was none."""
    error: Mapped[str | None]


class Acknowledgement(Base):
    """The CONTRL that answers a received interchange."""

    __tablename__ = "acknowledgements"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    interchange_id: Mapped[UUID] = mapped_column(ForeignKey("interchanges.id"), unique=True)
    control_reference: Mapped[str] = mapped_column(unique=True)
    accepted: Mapped[bool]
    """False if the file or any message in it was rejected."""
    file_name: Mapped[str]
    content: Mapped[bytes]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    sent_at: Mapped[datetime | None]

    interchange: Mapped[Interchange] = relationship(back_populates="acknowledgement", lazy="raise")
