"""The business rules themselves: does a well-formed message also make sense?

Each check gets one message as a tree of groups, and yields what is wrong. Values it can't
judge, such as a missing price or an unknown date format, are left alone: a business rule only
speaks up when it is sure. The codes used here are explained in specs/d96a/codes.yaml, and a
test compares them with it.
"""

import re
from collections import defaultdict
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal

from edi_core.errors import ErrorCode, Issue
from edi_core.structure import Group
from edi_core.tree import Segment

# Qualifiers: the code that says which quantity, amount or price a segment holds.
ORDERED, DESPATCHED, INVOICED = "21", "12", "47"  # 6063
LINE_AMOUNT, LINE_TOTAL, INVOICE_TOTAL = "203", "79", "77"  # 5025
TAX_AMOUNT, TAXABLE_AMOUNT, TAX_TOTAL = "124", "125", "176"  # 5025
NET_PRICE = "AAA"  # 5125, already includes allowances and charges
ORDER_NUMBER = "ON"  # 1153
GTIN_TYPES = ("EN", "UP")  # 7143
EAN_AGENCY = "9"  # 3055
EAN_PARTNER = "14"  # 0007

type Settings = Mapping[str, Decimal]


@dataclass(frozen=True, slots=True)
class Context:
    """What the rules need to know beyond the message itself."""

    today: date
    date_formats: Mapping[str, str]
    """Code list 2379: format codes and their patterns, such as 102: CCYYMMDD."""
    ordered: Mapping[str, Mapping[str, Decimal]] = field(default_factory=dict)
    """Order number to item number to the quantity still open. Unknown orders are not checked."""


# --- Amounts --------------------------------------------------------------------------------


def check_line_amounts(message: Group, settings: Settings, context: Context) -> Iterator[Issue]:
    """Quantity times net price must equal the line amount."""
    # An invoice may repeat the ordered quantity, but charges for the invoiced one.
    qualifier = INVOICED if message.trigger.value(2) == "INVOIC" else ORDERED
    for line in lines_of(message):
        quantity = _quantity(line, qualifier)
        price = next((p for p in _prices(line) if p.value(1) == NET_PRICE), None)
        amount = _amount(line, LINE_AMOUNT)
        if quantity is None or price is None or amount is None:
            continue
        unit_price = number(price.value(1, 2))
        basis = number(price.value(1, 5)) or Decimal(1)  # the price may be per 100 pieces
        if unit_price is None:
            continue
        expected = quantity[1] * unit_price / basis
        if abs(expected - amount[1]) > settings["tolerance"]:
            yield _issue(
                ErrorCode.WRONG_LINE_AMOUNT,
                f"line {line.trigger.value(1)} has amount {amount[1]}, but "
                f"{quantity[1]} x {unit_price}{f' per {basis}' if basis != 1 else ''} "
                f"is {_short(expected)}",
                amount[0],
                (1, 2),
            )


def check_line_total(message: Group, settings: Settings, context: Context) -> Iterator[Issue]:
    """The line amounts must add up to the total of all lines."""
    total = _amount(message, LINE_TOTAL)
    amounts = [_amount(line, LINE_AMOUNT) for line in lines_of(message)]
    known = [amount[1] for amount in amounts if amount]
    if total is None or not known or len(known) < len(amounts):
        return
    if abs(sum(known) - total[1]) > settings["tolerance"]:
        yield _issue(
            ErrorCode.WRONG_LINE_TOTAL,
            f"the total of all lines is given as {total[1]}, but the lines add up to {sum(known)}",
            total[0],
            (1, 2),
        )


def check_tax_amounts(message: Group, settings: Settings, context: Context) -> Iterator[Issue]:
    """Each tax must equal its base times its rate, and the taxes must add up to their total."""
    taxes = _tax_summary(message)
    for group in taxes:
        base, tax = _amount(group, TAXABLE_AMOUNT), _amount(group, TAX_AMOUNT)
        rate = number(group.trigger.value(5, 4))
        if base is None or tax is None or rate is None:
            continue
        expected = base[1] * rate / 100
        if abs(expected - tax[1]) > settings["tolerance"]:
            yield _issue(
                ErrorCode.WRONG_TAX_AMOUNT,
                f"the tax is given as {tax[1]}, but {rate}% of {base[1]} is {_short(expected)}",
                tax[0],
                (1, 2),
            )
    total = _amount(message, TAX_TOTAL)
    parts = [tax[1] for group in taxes if (tax := _amount(group, TAX_AMOUNT))]
    if total and parts and abs(sum(parts) - total[1]) > settings["tolerance"]:
        yield _issue(
            ErrorCode.WRONG_TAX_AMOUNT,
            f"the total tax is given as {total[1]}, but the taxes add up to {sum(parts)}",
            total[0],
            (1, 2),
        )


def check_invoice_total(message: Group, settings: Settings, context: Context) -> Iterator[Issue]:
    """The invoice amount must equal the taxable amounts plus the taxes."""
    total = _amount(message, INVOICE_TOTAL)
    pairs = [(_amount(g, TAXABLE_AMOUNT), _amount(g, TAX_AMOUNT)) for g in _tax_summary(message)]
    if total is None or not pairs:
        return
    expected = Decimal(0)
    for base, tax in pairs:
        if base is None or tax is None:
            return
        expected += base[1] + tax[1]
    if abs(expected - total[1]) > settings["tolerance"]:
        yield _issue(
            ErrorCode.WRONG_INVOICE_TOTAL,
            f"the invoice amount is given as {total[1]}, but taxable amounts plus taxes are "
            f"{expected}",
            total[0],
            (1, 2),
        )


def _tax_summary(message: Group) -> list[Group]:
    """The tax groups after UNS. Earlier ones only announce a rate for the whole invoice."""
    section = next((s.position.offset for s in message.segments("UNS")), 0)
    return [g for g in message.groups("TAX") if g.trigger.position.offset > section]


# --- Dates ----------------------------------------------------------------------------------


def check_dates(message: Group, settings: Settings, context: Context) -> Iterator[Issue]:
    """Dates must exist in the calendar and must not lie far in the future."""
    for group in message.walk():
        for segment in group.segments("DTM"):
            pattern = context.date_formats.get(segment.value(1, 3).strip(), "")
            yield from check_date(segment, (1, 2), segment.value(1, 2), pattern, settings, context)


def check_date(
    segment: Segment,
    place: tuple[int, int],
    value: str,
    pattern: str,
    settings: Settings,
    context: Context,
) -> Iterator[Issue]:
    """Check one value against a pattern from code list 2379, such as CCYYMMDD."""
    layout = _strptime_layout(pattern)
    if not value.strip() or layout is None:
        return
    try:
        moments = _read_dates(value.strip(), pattern, layout)
    except ValueError:
        yield _issue(
            ErrorCode.INVALID_DATE, f"{value[:35]!r} is not a real date ({pattern})", segment, place
        )
        return
    latest = context.today + timedelta(days=int(settings["max_days_ahead"]))
    if len(moments) == 2 and moments[1] < moments[0]:
        yield _issue(
            ErrorCode.INVALID_DATE,
            f"the period {value[:35]!r} ends before it starts",
            segment,
            place,
        )
    elif moments[-1].date() > latest:
        yield _issue(
            ErrorCode.INVALID_DATE,
            f"{moments[-1].date()} is more than {settings['max_days_ahead']} days ahead",
            segment,
            place,
        )


def read_dates(value: str, pattern: str) -> list[datetime]:
    """One date, or the two ends of a period. Empty if the value doesn't fit the pattern."""
    layout = _strptime_layout(pattern)
    try:
        return _read_dates(value.strip(), pattern, layout) if layout else []
    except ValueError:
        return []


def _strptime_layout(pattern: str) -> str | None:
    """Turn CCYYMMDD into %Y%m%d. None for patterns without a year, or with weeks and so on."""
    directives = (("CCYY", "%Y"), ("YY", "%y"), ("DD", "%d"), ("HH", "%H"), ("SS", "%S"))
    first = pattern.removesuffix("ZZZ").split("-")[0]
    if "YY" not in first or not re.fullmatch(r"(?:CCYY|YY|MM|DD|HH|SS)+", first):
        return None
    month, _, rest = first.partition("MM")
    layout = month + ("%m" if "MM" in first else "") + rest.replace("MM", "%M")
    for token, directive in directives:
        layout = layout.replace(token, directive)
    return layout


def _read_dates(value: str, pattern: str, layout: str) -> list[datetime]:
    """One date, or the two ends of a period. Raises ValueError if it isn't one."""
    if pattern.endswith("ZZZ"):
        value, pattern = value[:-3], pattern[:-3]  # a time zone's letters
    size = len(pattern.split("-")[0])
    digits = value.replace("-", "", 1) if "-" in pattern else value
    if len(digits) != len(pattern.replace("-", "")) or not re.fullmatch(r"[0-9]+", digits):
        raise ValueError(value)
    parts = [digits[start : start + size] for start in range(0, len(digits), size)]
    return [datetime.strptime(part, layout) for part in parts]


# --- Item and location numbers --------------------------------------------------------------


def check_gtins(message: Group, settings: Settings, context: Context) -> Iterator[Issue]:
    """Barcode numbers must have a valid length and check digit."""
    for group in message.walk():
        # C212 is the third element of LIN, and the second to sixth of PIA.
        places: list[tuple[Segment, tuple[int, ...]]] = []
        places += [(segment, (3,)) for segment in group.segments("LIN")]
        places += [(segment, (2, 3, 4, 5, 6)) for segment in group.segments("PIA")]
        for segment, elements in places:
            for element in elements:
                item = segment.value(element, 1).strip()
                if segment.value(element, 2) not in GTIN_TYPES or not item:
                    continue
                if len(item) not in (8, 12, 13, 14) or not has_valid_check_digit(item):
                    yield _issue(
                        ErrorCode.INVALID_GTIN,
                        f"{item[:35]!r} is not a valid GTIN: {_gs1_problem(item, (8, 12, 13, 14))}",
                        segment,
                        (element, 1),
                    )


def check_glns(message: Group, settings: Settings, context: Context) -> Iterator[Issue]:
    """Location numbers must have 13 digits and a valid check digit."""
    for group in message.walk():
        for segment in [*group.segments("NAD"), *group.segments("LOC")]:
            if segment.value(2, 3) == EAN_AGENCY:
                yield from check_gln(segment, (2, 1))


def check_gln(segment: Segment, place: tuple[int, int]) -> Iterator[Issue]:
    gln = segment.value(*place).strip()
    if gln and (len(gln) != 13 or not has_valid_check_digit(gln)):
        problem = _gs1_problem(gln, (13,))
        yield _issue(
            ErrorCode.INVALID_GLN, f"{gln[:35]!r} is not a valid GLN: {problem}", segment, place
        )


def has_valid_check_digit(digits: str) -> bool:
    """GS1 modulo 10: weigh the digits 3, 1, 3, ... from the right, without the check digit."""
    return bool(re.fullmatch(r"[0-9]{2,}", digits)) and int(digits[-1]) == _check_digit(digits[:-1])


def _check_digit(body: str) -> int:
    total = sum(int(char) * (1 if index % 2 else 3) for index, char in enumerate(reversed(body)))
    return -total % 10


def _gs1_problem(digits: str, lengths: tuple[int, ...]) -> str:
    if not re.fullmatch(r"[0-9]+", digits):
        return "it holds more than digits"
    if len(digits) not in lengths:
        return f"it has {len(digits)} digits, not {' or '.join(map(str, lengths))}"
    return f"the check digit should be {_check_digit(digits[:-1])}"


# --- Lines and quantities -------------------------------------------------------------------


def check_line_numbers(message: Group, settings: Settings, context: Context) -> Iterator[Issue]:
    """Each line number may be used once."""
    seen: set[str] = set()
    for line in lines_of(message):
        text = line.trigger.value(1).strip()
        if not text:
            continue
        line_number = text.lstrip("0") or "0"
        if line_number in seen:
            yield _issue(
                ErrorCode.DUPLICATE_LINE_NUMBER,
                f"line number {text[:20]} is used more than once",
                line.trigger,
                (1, 1),
            )
        seen.add(line_number)


def check_despatched_quantities(
    message: Group, settings: Settings, context: Context
) -> Iterator[Issue]:
    """A despatch must not hold more of an item than was ordered, if the order is known."""
    despatched: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
    for order, item, quantity in _despatched(message):
        if order not in context.ordered:
            continue
        open_quantity = context.ordered[order].get(item, Decimal(0))
        despatched[order, item] += quantity[1]
        allowed = open_quantity * (1 + settings["tolerance_percent"] / 100)
        if despatched[order, item] > allowed:
            yield _issue(
                ErrorCode.DESPATCHED_TOO_MUCH,
                f"{despatched[order, item]} of item {item} are despatched, but order {order} "
                f"has {open_quantity}",
                quantity[0],
                (1, 2),
            )


def ordered_quantities(order: Group) -> tuple[str, dict[str, Decimal]]:
    """Order number and ordered quantity per item, from an ORDERS message."""
    order_number = next((s.value(2) for s in order.segments("BGM")), "").strip()
    items: dict[str, Decimal] = defaultdict(Decimal)
    for line in lines_of(order):
        item, quantity = line.trigger.value(3, 1).strip(), _quantity(line, ORDERED)
        if item and quantity:
            items[item] += quantity[1]
    return order_number, dict(items)


def despatched_quantities(message: Group) -> dict[str, dict[str, Decimal]]:
    """Order number to item to quantity, from a DESADV message."""
    found: dict[str, dict[str, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
    for order, item, quantity in _despatched(message):
        found[order][item] += quantity[1]
    return {order: dict(items) for order, items in found.items()}


def _despatched(message: Group) -> Iterator[tuple[str, str, tuple[Segment, Decimal]]]:
    """Order number, item and quantity of each line that has all three."""
    header_order = _order_number(message)
    for line in lines_of(message):
        order = _order_number(line) or header_order
        item = line.trigger.value(3, 1).strip()
        quantity = _quantity(line, DESPATCHED)
        if order and item and quantity:
            yield order, item, quantity


def _order_number(group: Group) -> str:
    references = [g.trigger for g in group.groups("RFF")]
    return next((s.value(1, 2).strip() for s in references if s.value(1) == ORDER_NUMBER), "")


# --- Reading values -------------------------------------------------------------------------


def lines_of(message: Group) -> list[Group]:
    """Every line item, at whatever depth the message type puts them."""
    return [group for group in message.walk() if group.trigger.tag == "LIN"]


def number(text: str) -> Decimal | None:
    """A number with either decimal mark, or None if it isn't one."""
    text = text.strip().replace(",", ".")
    return Decimal(text) if re.fullmatch(r"-?[0-9]+(?:\.[0-9]+)?", text) else None


def _prices(line: Group) -> list[Segment]:
    return [group.trigger for group in line.groups("PRI")]


def _quantity(line: Group, qualifier: str) -> tuple[Segment, Decimal] | None:
    return _qualified(line.segments("QTY"), qualifier)


def _amount(group: Group, qualifier: str) -> tuple[Segment, Decimal] | None:
    """An amount of this group. Some message types put each MOA in a small group of its own."""
    own = [g.trigger for g in group.groups("MOA")]
    return _qualified([*group.segments("MOA"), *own], qualifier)


def _qualified(segments: list[Segment], qualifier: str) -> tuple[Segment, Decimal] | None:
    for segment in segments:
        value = number(segment.value(1, 2))
        if segment.value(1) == qualifier and value is not None:
            return segment, value
    return None


def _short(value: Decimal) -> str:
    """Up to four decimals, without trailing zeros."""
    return f"{value:.4f}".rstrip("0").rstrip(".")


def _issue(code: ErrorCode, message: str, segment: Segment, place: tuple[int, int]) -> Issue:
    return Issue(code, message, segment.position, segment.tag, *place)
