"""Turns trades into files, as partners would send them: linked, mixed, sometimes wrong or twice.

The generator knows what it put into every file. So for each file, it also says what the hub has
to find: which messages are good, and for the others the one error code.
"""

import random
import re
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any

from catalog import TradingPartner
from edi_core import (
    Interchange,
    Message,
    Segment,
    ServiceChars,
    serialize,
)
from faults import FAULTS, NEEDS_THE_ORDER, Fault
from flows import Draft, make_large_order, make_trade

LATER = 100  # trades between an order, its despatch advice and its invoice


@dataclass(frozen=True, slots=True)
class Expected:
    """What the hub must make of one message. No fault and no code: it has to accept it."""

    kind: str
    number: str
    fault: str = ""
    code: str = ""


@dataclass(frozen=True, slots=True)
class File:
    partner: str
    name: str
    reference: str
    data: bytes = field(repr=False)
    messages: tuple[Expected, ...]
    copy_of: str = ""
    """The name of the same content, sent earlier."""

    def as_json(self) -> dict[str, Any]:
        """For the generator's list. Without the content."""
        return {name: value for name, value in asdict(self).items() if name != "data"} | {
            "size": len(self.data)
        }


@dataclass(frozen=True, slots=True)
class Mix:
    """How often what happens. Shares are between 0 and 1."""

    errors: float = 0.0
    """Of all messages."""
    duplicates: float = 0.0
    """Of all files."""
    sizes: tuple[tuple[int, int, float], ...] = ((1, 1, 0.60), (2, 5, 0.30), (6, 20, 0.10))
    """Messages per file: from, to, and the share of such files."""
    large_orders: float = 0.0
    """Of all trades: one more order, with some thousand lines."""
    in_any_order: bool = True
    """Files may overtake each other. Then no error is made that is only seen after another file."""


class Generator:
    def __init__(
        self, partners: list[TradingPartner], run: str, mix: Mix, now: datetime, seed: int = 1
    ) -> None:
        """`run` goes into every number, so that two runs never collide. Up to 7 characters."""
        self._partners, self._run, self._mix, self._now = partners, run, mix, now
        self._dice = random.Random(f"{seed}-{run}")
        self._waiting: dict[tuple[str, str], list[tuple[Draft, Fault | None]]] = defaultdict(list)
        self._target: dict[tuple[str, str], int] = {}
        self._by_id = {partner.id: partner for partner in partners}
        self._files = 0
        self._copies: list[tuple[int, File]] = []

    def files(self, trades: int) -> Iterator[File]:
        later: dict[int, list[tuple[TradingPartner, Draft, bool]]] = defaultdict(list)
        for number in range(trades + 2 * LATER):
            if number < trades:
                yield from self._start_trade(number, later)
            for partner, draft, order_is_good in later.pop(number, []):
                yield from self._send_earlier_ones(partner, draft)
                yield from self._add(partner, draft, self._fault(partner, draft, order_is_good))
        for partner_id, kind in list(self._waiting):
            yield from self._flush(self._by_id[partner_id], kind)
        for _, copy in self._copies:
            yield copy
        self._copies.clear()

    def _start_trade(
        self, number: int, later: dict[int, list[tuple[TradingPartner, Draft, bool]]]
    ) -> Iterator[File]:
        partner, name = self._dice.choice(self._partners), f"{self._run}-{number:06d}"
        today = self._now.date()
        trade = make_trade(partner, name, today, self._dice)
        fault = self._fault(partner, trade.order, False)
        yield from self._add(partner, trade.order, fault)
        later[number + LATER] += [(partner, one, fault is None) for one in trade.despatches]
        later[number + 2 * LATER].append((partner, trade.invoice, False))
        if self._dice.random() < self._mix.large_orders:
            lines = self._dice.randint(2000, 5000)
            large = make_large_order(partner, f"{name}-L", today, lines, self._dice)
            yield from self._add(partner, large, None)

    # --- Errors -----------------------------------------------------------------------------

    def _fault(self, partner: TradingPartner, draft: Draft, order_is_good: bool) -> Fault | None:
        if self._dice.random() >= self._mix.errors:
            return None
        order_is_known = order_is_good and not self._mix.in_any_order
        possible = [
            fault
            for fault in FAULTS
            if fault.fits(draft, partner.dialect)
            and (order_is_known or fault.code not in NEEDS_THE_ORDER)
        ]
        return self._dice.choice(possible)

    # --- Files ------------------------------------------------------------------------------

    def _add(self, partner: TradingPartner, draft: Draft, fault: Fault | None) -> Iterator[File]:
        """Collect messages of one type, until there are enough for a file."""
        if fault and fault.whole_file:
            yield from self._file(partner, [(draft, fault)])  # alone, so it only costs one message
            return
        key = (partner.id, draft.kind)
        self._waiting[key].append((draft, fault))
        if key not in self._target:
            shares = [share for _, _, share in self._mix.sizes]
            low, high, _ = self._dice.choices(self._mix.sizes, shares)[0]
            self._target[key] = self._dice.randint(low, high)
        if len(self._waiting[key]) >= self._target[key]:
            yield from self._flush(partner, draft.kind)

    def _send_earlier_ones(self, partner: TradingPartner, draft: Draft) -> Iterator[File]:
        """Nothing is despatched before it is ordered, or invoiced before it is despatched."""
        for kind in {"DESADV": ("ORDERS",), "INVOIC": ("ORDERS", "DESADV")}[draft.kind]:
            waiting = self._waiting.get((partner.id, kind), [])
            if any(trade_of(earlier) == trade_of(draft) for earlier, _ in waiting):
                yield from self._flush(partner, kind)

    def _flush(self, partner: TradingPartner, kind: str) -> Iterator[File]:
        self._target.pop((partner.id, kind), None)
        if drafts := self._waiting.pop((partner.id, kind), []):
            yield from self._file(partner, drafts)

    def _file(
        self, partner: TradingPartner, drafts: list[tuple[Draft, Fault | None]]
    ) -> Iterator[File]:
        self._files += 1
        reference = f"{self._run}{self._files:07d}"
        file = File(
            partner.id,
            f"{self._run}-{self._files:07d}.edi",
            reference,
            write(partner, drafts, reference, self._now, self._dice),
            tuple(
                Expected(draft.kind, draft.number, *((fault.name, fault.code) if fault else ()))
                for draft, fault in drafts
            ),
        )
        yield file
        if self._dice.random() < self._mix.duplicates:
            again = File(
                file.partner, f"{self._run}-{self._files:07d}-again.edi", reference, file.data,
                file.messages, file.name,
            )  # fmt: skip
            self._copies.append((self._files + self._dice.randint(0, 20), again))
        due = [copy for at, copy in self._copies if at <= self._files]
        self._copies = [entry for entry in self._copies if entry[0] > self._files]
        yield from due


def trade_of(draft: Draft) -> str:
    """The part of the number that an order and its followers share: "run-000042"."""
    return "-".join(draft.number.split("-")[1:3])


def write(
    partner: TradingPartner,
    drafts: list[tuple[Draft, Fault | None]],
    reference: str,
    now: datetime,
    dice: random.Random,
) -> bytes:
    """The bytes of a file, with the errors in it."""
    buyer, supplier = partner.company.gln, partner.supplier.gln
    orders = drafts[0][0].kind == "ORDERS"  # the partner buys, so the others come from the seller
    sender, receiver = (buyer, supplier) if orders else (supplier, buyer)
    header = Segment.build(
        "UNB", ("UNOC", "3"), (sender, "14"), (receiver, "14"),
        (f"{now:%y%m%d}", f"{now:%H%M}"), reference,
    )  # fmt: skip
    messages = []
    for number, (draft, fault) in enumerate(drafts, 1):
        written = fault.apply(draft, dice) if fault else draft
        unh = Segment.build("UNH", str(number), (draft.kind, "D", "96A", "UN"))
        messages.append(Message(unh, written.body, None))
    # Partner "b" writes everything into one line, as many systems do.
    file = Interchange(ServiceChars(), True, "UNOC", header, tuple(messages), None)
    data = serialize(file, line_breaks=partner.dialect == "a")
    for number, (_, fault) in enumerate(drafts, 1):
        if fault:
            data = _damage(data, fault, number, dice)
    return data


def _damage(data: bytes, fault: Fault, number: int, dice: random.Random) -> bytes:
    """Errors in the envelope. The serializer never makes them, so they are added afterwards."""
    trailer = re.compile(rb"UNT\+(\d+)\+(%d)'" % number)
    match fault.name:
        case "segment count in UNT":
            wrong = dice.randint(1, 3)
            return trailer.sub(lambda m: b"UNT+%d+%s'" % (int(m[1]) + wrong, m[2]), data)
        case "reference in UNT":
            return trailer.sub(rb"UNT+\g<1>+9999'", data)
        case "message count in UNZ":
            return re.sub(rb"UNZ\+(\d+)", lambda m: b"UNZ+%d" % (int(m[1]) + 1), data)
        case "reference in UNZ":
            return re.sub(rb"(UNZ\+\d+\+)[^']+'", rb"\g<1>WRONG'", data)
        case "file cut off":
            # After a letter or digit, so that the last segment is really unfinished.
            places = [m.end() for m in re.finditer(rb"[A-Z0-9]", data)]
            half = [at for at in places if len(data) // 2 < at < len(data) - 3]
            return data[: dice.choice(half)]
        case _:
            return data


def new_run(now: datetime) -> str:
    """Six characters for the time, enough for one run per second and a year."""
    digits, number = "0123456789abcdefghijklmnopqrstuvwxyz", int(now.timestamp()) % 36**6
    text = ""
    for _ in range(6):
        number, rest = divmod(number, 36)
        text = digits[rest] + text
    return text
