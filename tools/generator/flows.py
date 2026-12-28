"""One trade as three linked documents: an order, its despatch advice, and the invoice.

The amounts are calculated here and nowhere else, so they add up in every document. How a partner
writes them down is the dialect: "a" and "b" follow partner A and partner B.
"""

import random
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_FLOOR, ROUND_HALF_UP, Decimal

from catalog import Company, Product, TradingPartner
from edi_core import Segment

CENT = Decimal("0.01")


@dataclass(frozen=True, slots=True)
class Item:
    number: int
    product: Product
    quantity: Decimal

    @property
    def amount(self) -> Decimal:
        return (self.quantity * self.product.price).quantize(CENT, ROUND_HALF_UP)


@dataclass(frozen=True, slots=True)
class Draft:
    """A message without its envelope."""

    kind: str
    number: str
    body: tuple[Segment, ...]


@dataclass(frozen=True, slots=True)
class Trade:
    order: Draft
    despatches: tuple[Draft, ...]
    invoice: Draft


def make_trade(partner: TradingPartner, name: str, today: date, dice: random.Random) -> Trade:
    """`name` makes the document numbers unique, for example "x1-01-000042"."""
    items = _items(partner, dice)
    wanted = today + timedelta(days=dice.randint(3, 14))
    sent = wanted - timedelta(days=1)
    order_number, invoice_number = f"PO-{name}", f"RE-{name}"
    # Some orders come in two deliveries. Together they hold exactly what was ordered.
    parts = split(items, dice) if dice.random() < 0.15 else [items]
    despatches = [
        _despatch(partner, f"DA-{name}-{n}", order_number, part, sent)
        for n, part in enumerate(parts, 1)
    ]
    return Trade(
        _order(partner, order_number, items, today, wanted),
        tuple(despatches),
        _invoice(partner, invoice_number, order_number, despatches[0].number, items, wanted),
    )


def make_large_order(
    partner: TradingPartner, name: str, today: date, lines: int, dice: random.Random
) -> Draft:
    """More lines than there are products, so the products repeat."""
    items = [
        Item(n, partner.products[n % len(partner.products)], Decimal(dice.randint(1, 500)))
        for n in range(1, lines + 1)
    ]
    return _order(partner, f"PO-{name}", items, today, today + timedelta(days=7))


def _items(partner: TradingPartner, dice: random.Random) -> list[Item]:
    """Most orders are short, a few are long."""
    low, high = dice.choices([(1, 5), (6, 20), (21, 60)], [5, 4, 1])[0]
    size = min(dice.randint(low, high), len(partner.products))
    chosen = dice.sample(partner.products, size)
    return [Item(n, product, _quantity(product, dice)) for n, product in enumerate(chosen, 1)]


def _quantity(product: Product, dice: random.Random) -> Decimal:
    if product.by_weight:
        return Decimal(dice.randint(500, 250_000)) / 1000
    return Decimal(dice.choice((1, 6, 10, 12, 24)) * dice.randint(1, 40))


def split(items: list[Item], dice: random.Random) -> list[list[Item]]:
    first: list[Item] = []
    second: list[Item] = []
    for item in items:
        # Rounded down: a part of 0.9 kg must not become 1 kg, which is more than was ordered.
        part = (item.quantity * dice.randint(1, 9) / 10).to_integral_value(ROUND_FLOOR)
        for half, quantity in ((first, part), (second, item.quantity - part)):
            if quantity > 0:
                half.append(Item(item.number, item.product, quantity))
    return [half for half in (first, second) if half]


# --- The three documents --------------------------------------------------------------------


def _order(
    partner: TradingPartner, number: str, items: list[Item], today: date, wanted: date
) -> Draft:
    a = partner.dialect == "a"
    body = [
        Segment.build("BGM", "220", number, "9"),
        _date("137", today),
        _date("2" if a else "64", wanted),
        *_parties(partner, ship_to=a),
    ]
    if a:
        body.append(Segment.build("CUX", ("2", "EUR", "9")))
    for item in items:
        body += _line(partner, item, "21", with_text=a)
        if a:
            body.append(_amount("203", item.amount))
        body.append(Segment.build("PRI", ("AAA", str(item.product.price))))
    total = sum((item.amount for item in items), Decimal(0))
    body += [
        Segment.build("UNS", "S"),
        _amount("79", total),
        Segment.build("CNT", ("2", str(len(items)))),
    ]
    return Draft("ORDERS", number, tuple(body))


def _despatch(
    partner: TradingPartner, number: str, order: str, items: list[Item], sent: date
) -> Draft:
    body = [
        Segment.build("BGM", "351", number, "9"),
        Segment.build("DTM", ("137", f"{sent:%Y%m%d}1600", "203")),
        _date("11", sent),
        Segment.build("RFF", ("ON", order)),
        *_parties(partner, ship_to=True),
        Segment.build("CPS", "1"),
        Segment.build("PAC", str(1 + len(items) // 8)),
    ]
    for item in items:
        body += _line(partner, item, "12", with_text=False)
    body.append(Segment.build("CNT", ("2", str(len(items)))))
    return Draft("DESADV", number, tuple(body))


def _invoice(
    partner: TradingPartner, number: str, order: str, despatch: str, items: list[Item], day: date
) -> Draft:
    buyer, supplier = _parties(partner, ship_to=False)
    body = [
        Segment.build("BGM", "380", number, "9"),
        _date("137", day + timedelta(days=1)),
        _date("35", day),
        Segment.build("RFF", ("ON", order)),
        Segment.build("RFF", ("AAK", despatch)),
        buyer,
        supplier,
        Segment.build("RFF", ("VA", "DE000000000")),
        Segment.build("CUX", ("2", "EUR", "4")),
    ]
    net: dict[Decimal, Decimal] = defaultdict(Decimal)
    for item in items:
        body += _line(partner, item, "47", with_text=True)
        body.append(_amount("203", item.amount))
        body.append(Segment.build("PRI", ("AAA", str(item.product.price))))
        net[item.product.tax_rate] += item.amount
    taxes = {rate: (base * rate / 100).quantize(CENT, ROUND_HALF_UP) for rate, base in net.items()}
    body += [
        Segment.build("UNS", "S"),
        Segment.build("CNT", ("2", str(len(items)))),
        _amount("79", sum(net.values(), Decimal(0))),
        _amount("77", sum(net.values(), Decimal(0)) + sum(taxes.values(), Decimal(0))),
    ]
    for rate in sorted(net):
        body += [
            Segment.build("TAX", "7", "VAT", "", "", ("", "", "", str(rate)), "S"),
            _amount("125", net[rate]),
            _amount("124", taxes[rate]),
        ]
    return Draft("INVOIC", number, tuple(body))


# --- Parts ----------------------------------------------------------------------------------


def _line(partner: TradingPartner, item: Item, qualifier: str, with_text: bool) -> list[Segment]:
    product = item.product
    number, quantity = str(item.number), f"{item.quantity:f}"
    if partner.dialect == "a":
        made = [Segment.build("LIN", number, "", (product.gtin, "EN"))]
        unit: tuple[str, ...] = ("KGM" if product.by_weight else "PCE",)
    else:
        made = [
            Segment.build("LIN", number, "", (product.item, "IN")),
            Segment.build("PIA", "1", (product.gtin, "EN")),
        ]
        unit = ()
    if with_text:
        made.append(Segment.build("IMD", "F", "", ("", "", "", product.name)))
    return [*made, Segment.build("QTY", (qualifier, quantity, *unit))]


def _parties(partner: TradingPartner, ship_to: bool) -> list[Segment]:
    made = [_party("BY", partner.company), _party("SU", partner.supplier)]
    return [*made, _party("DP", partner.warehouse)] if ship_to else made


def _party(role: str, company: Company) -> Segment:
    return Segment.build(
        "NAD", role, (company.gln, "", "9"), "", company.name, company.street, company.city, "",
        company.postal_code, "DE",
    )  # fmt: skip


def _date(qualifier: str, day: date) -> Segment:
    return Segment.build("DTM", (qualifier, f"{day:%Y%m%d}", "102"))


def _amount(qualifier: str, amount: Decimal) -> Segment:
    return Segment.build("MOA", (qualifier, f"{amount:.2f}"))
