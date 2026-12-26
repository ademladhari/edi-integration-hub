"""The canonical documents: one shape for every partner, which is what the ERP receives.

Amounts and quantities are written as text in JSON ("0.89"), so no program that reads them can
turn them into an inexact floating-point number.
"""

from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

Text = Annotated[str, Field(min_length=1)]
Quantity = Annotated[Decimal, Field(gt=0)]
Currency = Annotated[str, Field(pattern="^[A-Z]{3}$")]


class Canonical(BaseModel):
    """Unknown fields are refused, so a typing error in a mapping can't go unnoticed."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class Party(Canonical):
    gln: Text
    name: Text | None = None
    street: Text | None = None
    city: Text | None = None
    postal_code: Text | None = None
    country: Text | None = None


class Line(Canonical):
    number: Text
    sku: Text = Field(description="Our own item number")
    gtin: Text | None = None
    description: Text | None = None
    quantity: Quantity
    unit: Text


class PricedLine(Line):
    unit_price: Decimal | None = None
    amount: Decimal | None = None


class Order(Canonical):
    document_type: Literal["order"] = "order"
    number: Text
    issued: date
    requested_delivery: date | None = None
    currency: Currency | None = None
    buyer: Party
    supplier: Party
    ship_to: Party | None = None
    lines: list[PricedLine] = Field(min_length=1)
    total: Decimal | None = None


class DespatchAdvice(Canonical):
    document_type: Literal["despatch_advice"] = "despatch_advice"
    number: Text
    issued: date
    despatched: date | None = None
    order_number: Text
    buyer: Party
    supplier: Party
    ship_to: Party | None = None
    lines: list[Line] = Field(min_length=1)


class Tax(Canonical):
    rate: Decimal = Field(description="Percent")
    taxable: Decimal
    amount: Decimal


class Invoice(Canonical):
    document_type: Literal["invoice"] = "invoice"
    number: Text
    issued: date
    delivered: date | None = None
    order_number: Text | None = None
    despatch_advice: Text | None = None
    currency: Currency
    buyer: Party
    supplier: Party
    supplier_vat_number: Text | None = None
    lines: list[PricedLine] = Field(min_length=1)
    net_total: Decimal
    taxes: list[Tax] = []
    total: Decimal = Field(description="What the buyer has to pay")


type Document = Order | DespatchAdvice | Invoice

DOCUMENTS: dict[str, type[Document]] = {
    "ORDERS": Order,
    "DESADV": DespatchAdvice,
    "INVOIC": Invoice,
}
