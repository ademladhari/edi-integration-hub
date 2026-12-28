"""Errors to put into good messages, each with the one error code that the hub must answer with.

A fault breaks exactly one rule. Where a wrong value would also upset another check, that one is
kept in balance: a wrong tax amount, for example, also changes the invoice total, so that only the
tax is wrong. So the hub is right only if it finds this code, and no other.
"""

import random
from collections.abc import Callable
from dataclasses import dataclass, replace
from decimal import Decimal

from edi_core import ErrorCode, Segment
from flows import Draft

type Body = tuple[Segment, ...]
type Change = Callable[[Body, random.Random], Body]

ALL = ("ORDERS", "DESADV", "INVOIC")


@dataclass(frozen=True, slots=True)
class Fault:
    name: str
    family: str
    code: ErrorCode
    change: Change | None = None
    """Changes the message. None if the envelope is wrong instead (see batches.py)."""
    kinds: tuple[str, ...] = ALL
    dialects: tuple[str, ...] = ("a", "b")
    whole_file: bool = False
    """Rejects every message in the file."""

    def fits(self, draft: Draft, dialect: str) -> bool:
        if draft.kind not in self.kinds or dialect not in self.dialects:
            return False
        lines = sum(segment.tag == "LIN" for segment in draft.body)
        return self.code != ErrorCode.DUPLICATE_LINE_NUMBER or lines > 1

    def apply(self, draft: Draft, dice: random.Random) -> Draft:
        return replace(draft, body=self.change(draft.body, dice)) if self.change else draft


# --- Tools ----------------------------------------------------------------------------------


def _find(body: Body, tag: str, qualifier: str = "") -> list[int]:
    return [i for i, one in enumerate(body) if one.tag == tag and qualifier in ("", one.value(1))]


def _without(tag: str) -> Change:
    return lambda body, _: tuple(segment for segment in body if segment.tag != tag)


def _set(segment: Segment, element: int, component: int, value: str) -> Segment:
    elements = [list(one.components) for one in segment.elements]
    elements[element - 1][component - 1] = value
    return Segment.build(segment.tag, *(tuple(one) for one in elements))


def _put(tag: str, qualifier: str, element: int, component: int, value: str) -> Change:
    """Write this value into one segment of a kind, chosen by chance."""

    def change(body: Body, dice: random.Random) -> Body:
        at = dice.choice(_find(body, tag, qualifier))
        return (*body[:at], _set(body[at], element, component, value), *body[at + 1 :])

    return change


def _add_to(tag: str, qualifier: str, by: Decimal) -> Change:
    """Raise an amount. The first one, because the totals stand only once."""

    def change(body: Body, _: random.Random) -> Body:
        at = _find(body, tag, qualifier)[0]
        raised = f"{Decimal(body[at].value(1, 2)) + by:.2f}"
        return (*body[:at], _set(body[at], 1, 2, raised), *body[at + 1 :])

    return change


def _both(first: Change, second: Change) -> Change:
    return lambda body, dice: second(first(body, dice), dice)


def _wrong_check_digit(tags: tuple[str, ...], element: int, needs: str = "") -> Change:
    """Change the last digit. One digit off is always noticed."""

    def change(body: Body, dice: random.Random) -> Body:
        fits = [
            i
            for i, one in enumerate(body)
            if one.tag in tags and (not needs or one.value(element, 2) == needs)
        ]
        at = dice.choice(fits)
        number = body[at].value(element, 1)
        wrong = number[:-1] + str((int(number[-1]) + dice.randint(1, 9)) % 10)
        return (*body[:at], _set(body[at], element, 1, wrong), *body[at + 1 :])

    return change


def _repeat_line_number(body: Body, dice: random.Random) -> Body:
    lines = _find(body, "LIN")
    source, target = dice.sample(lines, 2)
    changed = _set(body[target], 1, 1, body[source].value(1))
    return (*body[:target], changed, *body[target + 1 :])


def _unknown_segment(body: Body, dice: random.Random) -> Body:
    at = dice.choice(_find(body, "NAD"))
    return (*body[:at], Segment.build("XYZ", "1"), *body[at:])


def _date_after_parties(body: Body, _: random.Random) -> Body:
    """The first segment moves to where only its successors may be."""
    return (*body[1:3], body[0], *body[3:])


def _despatch_far_too_much(body: Body, dice: random.Random) -> Body:
    at = dice.choice(_find(body, "QTY"))
    # More than was ordered, even if this is only a part of it.
    more = f"{Decimal(body[at].value(1, 2)) * 20 + 1:f}"
    return (*body[:at], _set(body[at], 1, 2, more), *body[at + 1 :])


# --- The list -------------------------------------------------------------------------------

EURO = Decimal(1)
COUNT, MISSING, CODES = "wrong envelope count", "missing segment", "bad code"
DIGIT, TOTALS, OTHER = "bad check digit", "totals that don't match", "other"

FAULTS = (
    Fault("segment count in UNT", COUNT, ErrorCode.COUNT_MISMATCH),
    Fault("message count in UNZ", COUNT, ErrorCode.COUNT_MISMATCH, whole_file=True),
    Fault("no BGM", MISSING, ErrorCode.MISSING_SEGMENT, _without("BGM")),
    Fault("no date", MISSING, ErrorCode.MISSING_SEGMENT, _without("DTM"), ("ORDERS", "INVOIC")),
    Fault("no UNS", MISSING, ErrorCode.MISSING_SEGMENT, _without("UNS"), ("ORDERS",)),
    Fault("unknown document type", CODES, ErrorCode.UNKNOWN_CODE, _put("BGM", "", 1, 1, "XX9")),
    Fault("unknown party role", CODES, ErrorCode.UNKNOWN_CODE, _put("NAD", "", 1, 1, "Q9Z")),
    Fault("unknown date format", CODES, ErrorCode.UNKNOWN_CODE, _put("DTM", "", 1, 3, "999")),
    # Not in a despatch advice: such an item was never ordered, so there it would be two errors.
    Fault("GTIN", DIGIT, ErrorCode.INVALID_GTIN, _wrong_check_digit(("LIN",), 3),
          ("ORDERS", "INVOIC"), ("a",)),
    Fault("GTIN in PIA", DIGIT, ErrorCode.INVALID_GTIN, _wrong_check_digit(("PIA",), 2, "EN"),
          dialects=("b",)),
    Fault("GLN of a party", DIGIT, ErrorCode.INVALID_GLN, _wrong_check_digit(("NAD",), 2)),
    # The price is changed, not the amount: the amount is also part of the total.
    Fault("line amount", TOTALS, ErrorCode.WRONG_LINE_AMOUNT, _add_to("PRI", "AAA", EURO),
          ("ORDERS",), ("a",)),
    Fault("line amount in an invoice", TOTALS, ErrorCode.WRONG_LINE_AMOUNT,
          _add_to("PRI", "AAA", EURO), ("INVOIC",)),
    Fault("total of the lines", TOTALS, ErrorCode.WRONG_LINE_TOTAL, _add_to("MOA", "79", EURO),
          ("ORDERS",), ("a",)),
    Fault("total of the lines in an invoice", TOTALS, ErrorCode.WRONG_LINE_TOTAL,
          _add_to("MOA", "79", EURO), ("INVOIC",)),
    Fault("tax amount", TOTALS, ErrorCode.WRONG_TAX_AMOUNT,
          _both(_add_to("MOA", "124", EURO), _add_to("MOA", "77", EURO)), ("INVOIC",)),
    Fault("invoice total", TOTALS, ErrorCode.WRONG_INVOICE_TOTAL, _add_to("MOA", "77", EURO),
          ("INVOIC",)),
    Fault("a date that doesn't exist", OTHER, ErrorCode.INVALID_DATE,
          _put("DTM", "", 1, 2, "20270230"), ("ORDERS", "INVOIC")),
    Fault("letters in a quantity", OTHER, ErrorCode.INVALID_TYPE, _put("QTY", "", 1, 2, "12O")),
    Fault("document number too long", OTHER, ErrorCode.TOO_LONG, _put("BGM", "", 2, 1, "9" * 36)),
    Fault("line number used twice", OTHER, ErrorCode.DUPLICATE_LINE_NUMBER, _repeat_line_number),
    Fault("unknown segment", OTHER, ErrorCode.UNKNOWN_SEGMENT, _unknown_segment),
    Fault("segments in the wrong order", OTHER, ErrorCode.WRONG_ORDER, _date_after_parties),
    Fault("reference in UNT", OTHER, ErrorCode.REFERENCE_MISMATCH),
    Fault("reference in UNZ", OTHER, ErrorCode.REFERENCE_MISMATCH, whole_file=True),
    Fault("file cut off", OTHER, ErrorCode.UNTERMINATED_SEGMENT, whole_file=True),
    Fault("more despatched than ordered", OTHER, ErrorCode.DESPATCHED_TOO_MUCH,
          _despatch_far_too_much, ("DESADV",)),
)  # fmt: skip

NEEDS_THE_ORDER = (ErrorCode.DESPATCHED_TOO_MUCH,)
"""Only found if the order was processed before, so not while files overtake each other."""
