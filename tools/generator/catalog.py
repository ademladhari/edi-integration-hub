"""Invented trading partners and their products.

Every number starts with 952, which GS1 keeps for examples: it can never belong to a real company.
"""

import random
from dataclasses import dataclass
from decimal import Decimal

FIRST = (
    *("Nord", "Süd", "Alt", "Neu", "Berg", "Tal", "See", "Wald", "Stein", "Linden"),
    *("Hafen", "Brück", "Silber", "Grün", "Sonnen", "Mühlen", "Markt", "Eichen"),
)
SECOND = (
    *("feld", "hof", "land", "kauf", "tor", "berg", "kontor", "garten", "quell", "stern"),
    *("handel", "winkel"),
)
KINDS = ("Markt GmbH", "Handels AG", "Lebensmittel KG", "Frische GmbH & Co. KG", "Großhandel eG")
STREETS = ("Lindenstraße", "Hafenweg", "Am Markt", "Müllerring", "Königsallee", "Industriestraße")
CITIES = (
    *(("Berlin", "10115"), ("Hamburg", "20457"), ("Köln", "50667"), ("Bremen", "28195")),
    *(("München", "80331"), ("Leipzig", "04109"), ("Nürnberg", "90402"), ("Kiel", "24103")),
)
GOODS = (
    *("Whole milk 3.5%", "Butter", "Gouda", "Yoghurt", "Rye bread", "Apple juice", "Eggs, size M"),
    *("Spaghetti", "Olive oil", "Coffee, ground", "Müsli", "Honey", "Orange marmalade", "Rice"),
    *(
        "Tomatoes, peeled",
        "Baker's yeast",
        "Oat drink",
        "Mineral water",
        "Mustard",
        "Crème fraîche",
    ),
)
SIZES = ("100 g", "250 g", "500 g", "1 kg", "0.5 l", "1 l", "6 x 1 l")
TAX_RATES = (Decimal(7), Decimal(19))


def with_check_digit(body: str) -> str:
    """Complete a GLN or GTIN. Written apart from the hub's own check, which it has to pass."""
    total = 0
    for place, digit in enumerate(reversed(body)):
        total += int(digit) * (3 if place % 2 == 0 else 1)
    return body + str((10 - total % 10) % 10)


@dataclass(frozen=True, slots=True)
class Company:
    gln: str
    name: str
    street: str
    city: str
    postal_code: str


@dataclass(frozen=True, slots=True)
class Product:
    gtin: str
    item: str
    """The partner's own number for it."""
    sku: str
    """Ours."""
    name: str
    price: Decimal
    by_weight: bool
    tax_rate: Decimal


@dataclass(frozen=True, slots=True)
class TradingPartner:
    id: str
    """The SFTP account."""
    dialect: str
    """Writes its messages like partner "a" or like partner "b"."""
    company: Company
    supplier: Company
    warehouse: Company
    products: tuple[Product, ...]


def make_partners(count: int, seed: int = 1, prefix: str = "sim") -> list[TradingPartner]:
    """The same seed always gives the same partners."""
    return [_partner(number, seed, prefix) for number in range(1, count + 1)]


def _partner(number: int, seed: int, prefix: str) -> TradingPartner:
    dice = random.Random(f"{seed}-{prefix}-{number}")
    # 3 digits of GS1, 5 for the partner, 4 for a place or product, and the check digit.
    stem = f"952{number:05d}"
    names = random.Random(seed).sample([a + b for a in FIRST for b in SECOND], 200)
    name = f"{names[(number - 1) % 200].capitalize()} {dice.choice(KINDS)}"
    dialect = "a" if number % 3 else "b"
    return TradingPartner(
        id=f"{prefix}-{number:02d}",
        dialect=dialect,
        company=_company(stem + "0001", name, dice),
        supplier=_company("952999990001", "Müller Molkerei AG", dice),
        warehouse=_company(stem + "0002", f"{name.split()[0]} Lager", dice),
        products=tuple(_product(stem, index, dialect, dice) for index in range(1, 61)),
    )


def sample_partners(seed: int = 1) -> list[TradingPartner]:
    """Partners A and B of this repo, with the few products that their mappings know."""
    goods = (("9522000010014", "NH-4711", "MILK-1L", "Whole milk 3.5%, 1 l carton", "0.89"),
             ("9522000010021", "NH-4712", "BUTTER-250G", "Butter, 250 g", "2.15"))  # fmt: skip
    products = tuple(
        Product(gtin, item, sku, name, Decimal(price), False, TAX_RATES[0])
        for gtin, item, sku, name, price in goods
    )
    dice = random.Random(seed)
    supplier = _company("952200000002", "Müller Molkerei AG", dice)
    warehouse = _company("952100000103", "Testmarkt Lager Nord", dice)
    return [
        TradingPartner(
            f"partner-{dialect}", dialect, _company(body, name, dice), supplier, warehouse, products
        )
        for dialect, body, name in (
            ("a", "952100000001", "Testmarkt GmbH"),
            ("b", "952100000001", "Nordhandel AG"),
        )
    ]


def _company(body: str, name: str, dice: random.Random) -> Company:
    city, code = dice.choice(CITIES)
    street = f"{dice.choice(STREETS)} {dice.randint(1, 120)}"
    return Company(with_check_digit(body), name, street, city, code)


def _product(stem: str, index: int, dialect: str, dice: random.Random) -> Product:
    by_weight = dialect == "a" and dice.random() < 0.15  # dialect "b" only knows pieces
    size = "loose" if by_weight else dice.choice(SIZES)
    return Product(
        gtin=with_check_digit(f"{stem}{1000 + index}"),
        item=f"{dice.choice('ABCDEFGH')}{dice.randint(10, 99)}-{index:04d}",
        sku=f"SKU-{stem[3:]}-{index:03d}",
        name=f"{dice.choice(GOODS)}, {size}",
        price=Decimal(dice.randint(29, 2499)) / 100,
        by_weight=by_weight,
        tax_rate=TAX_RATES[0] if dice.random() < 0.8 else TAX_RATES[1],
    )
