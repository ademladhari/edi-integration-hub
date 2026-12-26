"""How the pretend ERP answers an order: accept it, change it, or reject it."""

from datetime import date
from decimal import ROUND_CEILING, Decimal
from typing import Any, Literal

Decision = Literal["accepted", "changed", "rejected"]

REASONS = {
    "accepted": None,
    "changed": "Not enough in stock, the rest is cancelled",
    "rejected": "The requested delivery date can't be met",
}


def answer_order(order: dict[str, Any], decision: Decision, today: date) -> dict[str, Any]:
    """The order response. A change cuts the first line to 80 percent, a rejection cuts them all."""
    lines = [_line(line, decision, n == 0) for n, line in enumerate(order.get("lines", []))]
    answer = {
        "document_type": "order_response",
        "number": f"OR-{order['number']}"[:35],
        "issued": today.isoformat(),
        "order_number": order["number"],
        "decision": decision,
        "reason": REASONS[decision],
        "delivery": order.get("requested_delivery") if decision != "rejected" else None,
        "currency": order.get("currency"),
        "buyer": order.get("buyer"),
        "supplier": order.get("supplier"),
        "lines": lines,
    }
    return {name: value for name, value in answer.items() if value is not None}


def _line(line: dict[str, Any], decision: Decision, is_first: bool) -> dict[str, Any]:
    ordered = Decimal(line.get("quantity", 0))
    confirmed, verdict = ordered, "accepted"
    if decision == "rejected":
        confirmed, verdict = Decimal(0), "rejected"
    elif decision == "changed" and is_first:
        # Rounded up, so one ordered piece doesn't become none.
        confirmed = (ordered * Decimal("0.8")).to_integral_value(ROUND_CEILING)
        verdict = "changed"
    kept = {
        name: line[name] for name in ("number", "sku", "gtin", "unit", "unit_price") if name in line
    }
    return kept | {"decision": verdict, "ordered": str(ordered), "confirmed": str(confirmed)}
