"""The generated messages: consistent, reproducible, and wrong only where they should be."""

import random
import shutil
from collections import defaultdict
from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import pytest

from accounts import remove_folders, set_accounts, write_folder
from batches import File, Generator, Mix, new_run
from catalog import make_partners, sample_partners, with_check_digit
from check import Tally, check, report, run_part
from edi_core import (
    DEFAULT_RULES,
    Directory,
    check_business_rules,
    load_directory,
    parse,
    validate,
)
from edi_mapping import DespatchAdvice, Invoice, Order, load_mapping
from faults import FAULTS
from flows import Item, make_large_order, make_trade, split
from hub_common.partners import read_partners

ROOT = Path(__file__).parents[3]
NOW = datetime(2026, 12, 26, 10, 30)
PARTNERS = make_partners(3)


@pytest.fixture(scope="module")
def directory() -> Directory:
    return load_directory(ROOT / "specs")


def generate(trades: int, mix: Mix | None = None, seed: int = 1) -> list[File]:
    return list(Generator(PARTNERS, "t1", mix or Mix(), NOW, seed).files(trades))


@pytest.mark.parametrize(
    "number",
    ["4006381333931", "9521000000018", "9522000010014", "96385074"],  # known from outside
)
def test_check_digits(number: str) -> None:
    assert with_check_digit(number[:-1]) == number


def test_every_partner_is_different_and_nobody_real() -> None:
    partners = make_partners(100)
    assert len({partner.company.gln for partner in partners}) == 100
    assert len({partner.company.name for partner in partners}) == 100
    gtins = [product.gtin for partner in partners for product in partner.products]
    assert len(set(gtins)) == len(gtins) == 6000
    assert all(gtin.startswith("952") for gtin in gtins), "952 is kept for examples by GS1"
    assert {partner.dialect for partner in partners} == {"a", "b"}


def test_the_same_seed_gives_the_same_files() -> None:
    mix = Mix(errors=0.3, duplicates=0.2, large_orders=0.05)
    assert generate(40, mix) == generate(40, mix)
    assert generate(40, mix) != generate(40, mix, seed=2)


def test_two_runs_never_share_a_number() -> None:
    assert new_run(NOW) != new_run(datetime(2026, 12, 26, 10, 30, 1))
    assert len(new_run(NOW)) == 6
    assert all(len(file.reference) <= 14 for file in generate(5))


def test_every_made_error_is_the_one_that_the_hub_finds() -> None:
    """The heart of it. `make generator-check` does the same with far more messages."""
    tally = Tally()
    for part in range(3):
        tally.add(run_part(part, trades=170, partners=3, errors=0.5, now=NOW))
    assert tally.surprises == []
    assert tally.good == tally.good_accepted
    assert tally.made == tally.caught
    assert set(tally.made) == {fault.name for fault in FAULTS}, "each kind was made"
    text = report(tally, 1.0, 3, NOW)
    assert text.count("**100%**") == 2


def test_partners_a_and_b_can_send_generated_messages(directory: Directory) -> None:
    """The failure tests use them, with the mappings that are in this repo."""
    files = list(Generator(sample_partners(), "t1", Mix(), NOW).files(60))
    assert check(files, directory, NOW).surprises == []
    for file in files:
        folder = ROOT / "mappings" / "partners" / file.partner
        for message, expected in zip(parse(file.data).messages, file.messages, strict=True):
            document = load_mapping(folder, expected.kind).apply(message, directory)
            assert document.number == expected.number
    assert {file.partner for file in files} == {"partner-a", "partner-b"}


def test_the_check_notices_a_hub_that_is_wrong(directory: Directory) -> None:
    files = generate(3)
    broken = replace(files[0], data=files[0].data.replace(b"BGM+220", b"BGM+XX9"))
    tally = check([broken], directory, NOW)
    assert tally.good_accepted.total() < tally.good.total()
    assert "UNKNOWN_CODE" in tally.surprises[0]
    assert "**100%**" not in report(tally, 1.0, 3, NOW)


def test_an_order_comes_before_its_despatch_and_that_before_the_invoice() -> None:
    place: dict[str, dict[str, list[int]]] = defaultdict(lambda: defaultdict(list))
    for at, file in enumerate(generate(120, Mix(sizes=((1, 6, 1.0),)))):
        for message in file.messages:
            place[message.number.split("-")[2]][message.kind].append(at)
    assert len(place) == 120
    for kinds in place.values():
        assert set(kinds) == {"ORDERS", "DESADV", "INVOIC"}
        assert max(kinds["ORDERS"]) < min(kinds["DESADV"])
        assert max(kinds["DESADV"]) < min(kinds["INVOIC"])


def test_copies_come_later_and_are_identical() -> None:
    files = generate(60, Mix(duplicates=0.5))
    by_name = {file.name: at for at, file in enumerate(files)}
    copies = [file for file in files if file.copy_of]
    assert len(copies) > 10
    assert len(by_name) == len(files)
    for copy in copies:
        original = files[by_name[copy.copy_of]]
        assert by_name[copy.name] > by_name[original.name]
        assert (copy.data, copy.partner, copy.reference) == (
            original.data,
            original.partner,
            original.reference,
        )


@pytest.mark.parametrize("partner", PARTNERS, ids=lambda partner: partner.dialect)
def test_a_trade_through_the_mapping(partner, tmp_path: Path, directory: Directory) -> None:  # type: ignore[no-untyped-def]
    """The amounts add up once more after the way through the hub's mapping."""
    for model in ("partner-a", "partner-b"):
        shutil.copytree(ROOT / "mappings" / "partners" / model, tmp_path / model)
    write_folder(partner, tmp_path)
    generator = Generator([partner], "map", Mix(sizes=((1, 1, 1.0),)), NOW)
    orders: dict[str, Order] = {}
    invoices: dict[str, Invoice] = {}
    despatched: dict[str, dict[str, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
    for file in generator.files(12):
        interchange = parse(file.data)
        assert validate(interchange, directory) == ()
        assert check_business_rules(interchange, directory, DEFAULT_RULES, NOW.date(), {}) == ()
        (message,) = interchange.messages
        kind = message.header.value(2)
        document = load_mapping(tmp_path / partner.id, kind).apply(message, directory)
        match document:
            case Order():
                orders[document.number] = document
            case Invoice():
                assert document.order_number
                invoices[document.order_number] = document
            case DespatchAdvice():
                for line in document.lines:
                    despatched[document.order_number][line.sku] += line.quantity
    assert len(orders) == len(invoices) == len(despatched) == 12
    for number, order in orders.items():
        invoice = invoices[number]
        ordered = {line.sku: line.quantity for line in order.lines}
        assert ordered == despatched[number]
        assert ordered == {line.sku: line.quantity for line in invoice.lines}
        amounts = [line.quantity * (line.unit_price or 0) for line in invoice.lines]
        net = sum(amount.quantize(Decimal("0.01"), "ROUND_HALF_UP") for amount in amounts)
        assert invoice.net_total == net
        assert invoice.total == net + sum(tax.amount for tax in invoice.taxes)


def test_a_large_order_has_thousands_of_lines() -> None:
    draft = make_large_order(PARTNERS[0], "x-1", NOW.date(), 3000, random.Random(1))
    assert sum(segment.tag == "LIN" for segment in draft.body) == 3000


def test_no_part_is_larger_than_the_whole() -> None:
    """Found by the check itself: one good message in 13,324 was rejected, and rightly so."""
    whole = [Item(1, PARTNERS[0].products[0], Decimal("0.882"))]
    for seed in range(50):
        parts = split(whole, random.Random(seed))
        assert all(item.quantity <= whole[0].quantity for part in parts for item in part)


def test_a_split_delivery_holds_what_was_ordered() -> None:
    dice = random.Random(3)
    trades = [make_trade(PARTNERS[0], f"s-{n}", NOW.date(), dice) for n in range(100)]
    split = [trade for trade in trades if len(trade.despatches) == 2]
    assert len(split) > 5
    for trade in split:
        parts = [s for one in trade.despatches for s in one.body if s.tag == "QTY"]
        ordered = [s for s in trade.order.body if s.tag == "QTY"]
        assert sum(Decimal(s.value(1, 2)) for s in parts) == sum(
            Decimal(s.value(1, 2)) for s in ordered
        )


# --- Accounts -------------------------------------------------------------------------------


def test_the_hub_can_read_the_folders_and_only_test_partners_are_removed(tmp_path: Path) -> None:
    for model in ("partner-a", "partner-b"):
        shutil.copytree(ROOT / "mappings" / "partners" / model, tmp_path / "partners" / model)
    for partner in PARTNERS:
        write_folder(partner, tmp_path / "partners")
    found, broken = read_partners(tmp_path)
    assert broken == {}
    names = [folder.id for folder in found]
    assert names == ["partner-a", "partner-b", "sim-01", "sim-02", "sim-03"]
    assert all(folder.silent_after_hours is None for folder in found if "sim" in folder.id)
    remove_folders(tmp_path / "partners", keep={"sim-02"})
    names = [folder.id for folder in read_partners(tmp_path)[0]]
    assert names == ["partner-a", "partner-b", "sim-02"]


def test_accounts_are_added_behind_the_others(tmp_path: Path) -> None:
    env = tmp_path / ".env"
    env.write_text("A=1\nSFTP_PARTNERS=partner-a sim-09 partner-b\nB=2\n", encoding="utf-8")
    assert set_accounts(env, ["sim-01"]) == ["partner-a", "partner-b", "sim-01"]
    assert env.read_text("utf-8") == "A=1\nSFTP_PARTNERS=partner-a partner-b sim-01\nB=2\n"
    assert set_accounts(env, []) == ["partner-a", "partner-b"]
