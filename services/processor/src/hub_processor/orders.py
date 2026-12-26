"""How much of each order is still open, so a despatch advice can be compared with it."""

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import replace
from decimal import Decimal
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession

from edi_core import Directory, parse, read_despatched_quantities, read_ordered_quantities
from edi_core import Interchange as File
from hub_common.archive import Archive
from hub_common.lifecycle import Status
from hub_common.models import Interchange, Message

NOT_ACCEPTED = (Status.RECEIVED, Status.DUPLICATE, Status.REJECTED)


async def open_quantities(
    session: AsyncSession,
    archive: Archive,
    directory: Directory,
    partner: str,
    order_numbers: Iterable[str],
    current: UUID,
) -> dict[str, dict[str, Decimal]]:
    """Order number to item to quantity: ordered, minus what was despatched before.

    Orders we never received are left out, and are not checked. The quantities are read from the
    archived files, which are the original and can't have changed.
    """
    numbers = sorted(set(order_numbers))
    for number in numbers:
        # Two despatch advices for one order must not both use up the same open quantity.
        # Always locking in the same sequence keeps two files from waiting for each other.
        key = func.hashtextextended(f"{partner}\n{number}", 0)
        await session.execute(select(func.pg_advisory_xact_lock(key)))
    accepted = (
        select(Message.order_number, Message.position, Interchange.archive_path)
        .join(Interchange)
        .where(
            Message.partner_id == partner,
            Message.status.not_in(NOT_ACCEPTED),
            Message.interchange_id != current,
        )
        .order_by(Message.order_number, Message.created_at.desc())
    )
    # If an order number was used twice, the newest order counts.
    orders = accepted.where(
        Message.message_type == "ORDERS", Message.order_number.in_(numbers)
    ).ext(distinct_on(Message.order_number))
    despatches = accepted.where(Message.despatched_orders.overlap(numbers))
    files: dict[str, File] = {}

    def file(path: str) -> File:
        if path not in files:
            files[path] = parse(archive.read(path))
        return files[path]

    ordered: dict[str, dict[str, Decimal]] = {}
    for number, position, path in (await session.execute(orders)).all():
        # This message alone: a rejected one in the same file may have the same number.
        whole = file(path)
        order = replace(whole, content=(whole.messages[position - 1],))
        (ordered[number],) = read_ordered_quantities(order, directory).values()
    despatched: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
    for _, position, path in (await session.execute(despatches)).all():
        message = file(path).messages[position - 1]
        for number, items in read_despatched_quantities(message, directory).items():
            for item, quantity in items.items():
                despatched[number, item] += quantity
    return {
        number: {item: quantity - despatched[number, item] for item, quantity in items.items()}
        for number, items in ordered.items()
    }
