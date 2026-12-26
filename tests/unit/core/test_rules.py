"""Business rules: a passing and a failing case for each, and the partner settings."""

from collections.abc import Mapping
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from edi_core import (
    DEFAULT_RULES,
    Directory,
    ErrorCode,
    Issue,
    RuleSettings,
    Severity,
    check_business_rules,
    parse,
    read_ordered_quantities,
    read_rule_settings,
    validate,
)
from edi_core.checks import has_valid_check_digit
from edi_core.rules import RULES

ROOT = Path(__file__).parents[3]
VALID = ROOT / "tests" / "samples" / "valid" / "messages"
INVALID = ROOT / "tests" / "samples" / "invalid" / "business"
TODAY = date(2026, 12, 25)

E = ErrorCode

# file: (rule that catches it, code, tag, segment number, element, component)
type Expected = tuple[str, ErrorCode, str, int, int, int]
EXPECTED: dict[str, Expected] = {
    "order-line-amount": ("line-amount", E.WRONG_LINE_AMOUNT, "MOA", 13, 1, 2),
    "invoice-line-amount": ("line-amount", E.WRONG_LINE_AMOUNT, "MOA", 20, 1, 2),
    "order-line-total": ("line-total", E.WRONG_LINE_TOTAL, "MOA", 21, 1, 2),
    "invoice-tax-amount": ("tax-amount", E.WRONG_TAX_AMOUNT, "MOA", 28, 1, 2),
    "invoice-total": ("invoice-total", E.WRONG_INVOICE_TOTAL, "MOA", 25, 1, 2),
    "date-not-real": ("dates", E.INVALID_DATE, "DTM", 5, 1, 2),
    "date-far-ahead": ("dates", E.INVALID_DATE, "DTM", 5, 1, 2),
    "file-date-not-real": ("dates", E.INVALID_DATE, "UNB", 1, 4, 1),
    "gtin-check-digit": ("gtin-check-digit", E.INVALID_GTIN, "LIN", 15, 3, 1),
    "gln-check-digit": ("gln-check-digit", E.INVALID_GLN, "NAD", 8, 2, 1),
    "file-gln-check-digit": ("gln-check-digit", E.INVALID_GLN, "UNB", 1, 3, 1),
    "duplicate-line-number": ("duplicate-line-number", E.DUPLICATE_LINE_NUMBER, "LIN", 15, 1, 1),
    "despatched-too-much": ("despatched-quantity", E.DESPATCHED_TOO_MUCH, "QTY", 15, 1, 2),
}


@pytest.fixture(scope="module")
def ordered(directory: Directory) -> dict[str, dict[str, Decimal]]:
    """The open order that the sample despatch advice refers to."""
    return read_ordered_quantities(parse((VALID / "orders.edi").read_bytes()), directory)


class Checker:
    """Runs the rules on changed copies of the valid samples."""

    def __init__(self, directory: Directory, ordered: Mapping[str, Mapping[str, Decimal]]) -> None:
        self.directory = directory
        self.ordered = ordered

    def data(self, data: bytes, settings: RuleSettings = DEFAULT_RULES) -> tuple[Issue, ...]:
        interchange = parse(data)
        return check_business_rules(interchange, self.directory, settings, TODAY, self.ordered)

    def sample(
        self, name: str, *changes: tuple[str, str], settings: RuleSettings = DEFAULT_RULES
    ) -> list[ErrorCode]:
        text = (VALID / f"{name}.edi").read_text("latin-1")
        for old, new in changes:
            assert old in text
            text = text.replace(old, new, 1)
        return [issue.code for issue in self.data(text.encode("latin-1"), settings)]


@pytest.fixture(scope="module")
def check(directory: Directory, ordered: dict[str, dict[str, Decimal]]) -> Checker:
    return Checker(directory, ordered)


# --- Samples --------------------------------------------------------------------------------


def test_every_sample_and_every_rule_is_covered() -> None:
    assert {path.stem for path in INVALID.glob("*.edi")} == set(EXPECTED)
    assert {rule for rule, *_ in EXPECTED.values()} == set(RULES)


@pytest.mark.parametrize("name", ["orders", "desadv", "invoic"])
def test_valid_messages_break_no_rule(name: str, check: Checker) -> None:
    assert check.data((VALID / f"{name}.edi").read_bytes()) == ()


@pytest.mark.parametrize(("name", "expected"), EXPECTED.items(), ids=EXPECTED)
def test_invalid_sample_breaks_exactly_its_rule(
    name: str, expected: Expected, check: Checker, directory: Directory
) -> None:
    data = (INVALID / f"{name}.edi").read_bytes()
    assert validate(parse(data), directory) == ()  # the syntax is fine, only the meaning isn't
    (issue,) = check.data(data)
    found = (issue.code, issue.tag, issue.position.segment, issue.element, issue.component)
    assert found == expected[1:]
    assert issue.severity is Severity.ERROR


@pytest.mark.parametrize(("name", "expected"), EXPECTED.items(), ids=EXPECTED)
def test_settings_change_the_result(name: str, expected: Expected, check: Checker) -> None:
    data = (INVALID / f"{name}.edi").read_bytes()
    assert check.data(data, read_rule_settings(f"rules: {{{expected[0]}: off}}")) == ()
    (issue,) = check.data(data, read_rule_settings(f"rules: {{{expected[0]}: warning}}"))
    assert issue.severity is Severity.WARNING


# --- Amounts --------------------------------------------------------------------------------


def test_messages_show_the_calculation(check: Checker) -> None:
    (line,) = check.data((INVALID / "invoice-line-amount.edi").read_bytes())
    assert line.message == "line 2 has amount 258.00, but 130 x 2.15 is 279.5"
    (tax,) = check.data((INVALID / "invoice-tax-amount.edi").read_bytes())
    assert tax.message == "the tax is given as 135.57, but 19% of 703.00 is 133.57"


@pytest.mark.parametrize(
    ("amount", "tolerance", "accepted"),
    [("445.01", "0.01", True), ("445.02", "0.01", False), ("445.02", "0.05", True)],
)
def test_line_amount_tolerance(amount: str, tolerance: str, accepted: bool, check: Checker) -> None:
    settings = read_rule_settings(
        f"rules: {{line-amount: {{tolerance: {tolerance}}}, line-total: off}}"
    )
    found = check.sample("orders", ("MOA+203:445.00", f"MOA+203:{amount}"), settings=settings)
    assert (found == []) is accepted


def test_price_can_be_per_hundred_pieces(check: Checker) -> None:
    assert check.sample("orders", ("PRI+AAA:0.89", "PRI+AAA:89:::100")) == []
    assert check.sample("orders", ("PRI+AAA:0.89", "PRI+AAA:0.89:::100")) == [E.WRONG_LINE_AMOUNT]


def test_comma_amounts_are_understood(check: Checker) -> None:
    assert check.sample("orders", ("MOA+203:445.00", "MOA+203:445,00")) == []
    assert check.sample("orders", ("PRI+AAA:0.89", "PRI+AAA:0,98")) == [E.WRONG_LINE_AMOUNT]


def test_an_invoice_is_checked_with_the_invoiced_quantity(check: Checker) -> None:
    both = ("QTY+47:500:PCE'", "QTY+21:600:PCE'\nQTY+47:500:PCE'")
    assert check.sample("invoic", both) == []


@pytest.mark.parametrize(
    ("name", "old", "new"),
    [
        pytest.param("orders", "PRI+AAA:0.89", "PRI+AAB:9.99", id="gross-price-only"),
        pytest.param("orders", "PRI+AAA:0.89", "PRI+AAA", id="price-without-value"),
        pytest.param("orders", "QTY+21:500:PCE", "QTY+12:400:PCE", id="other-quantity"),
        pytest.param("orders", "MOA+203:445.00", "MOA+66:1.00", id="line-without-amount"),
        pytest.param("orders", "MOA+79:703.00", "MOA+86:1.00", id="no-total-of-lines"),
        pytest.param("invoic", ":::19+S", ":::EXEMPT+S", id="tax-without-rate"),
        pytest.param("invoic", "MOA+124:133.57", "MOA+150:1.00", id="tax-without-amount"),
        pytest.param("desadv", "RFF+ON:PO-2026-1001", "RFF+ON:UNKNOWN", id="unknown-order"),
    ],
)
def test_rules_stay_silent_when_they_cannot_judge(
    name: str, old: str, new: str, check: Checker
) -> None:
    assert check.sample(name, (old, new)) == []


def test_tax_total_must_match_the_taxes(check: Checker) -> None:
    total = "MOA+77:836.57'"
    assert check.sample("invoic", (total, f"{total}\nMOA+176:133.57'")) == []
    assert check.sample("invoic", (total, f"{total}\nMOA+176:100.00'")) == [E.WRONG_TAX_AMOUNT]


def test_two_tax_rates_are_checked_separately(check: Checker) -> None:
    old = "TAX+7+VAT+++:::19+S'\nMOA+125:703.00'\nMOA+124:133.57'"
    new = (
        "TAX+7+VAT+++:::19+S'\nMOA+125:445.00'\nMOA+124:84.55'\n"
        "TAX+7+VAT+++:::7+S'\nMOA+125:258.00'\nMOA+124:18.06'"
    )
    assert check.sample("invoic", (old, new), ("MOA+77:836.57", "MOA+77:805.61")) == []
    found = check.sample("invoic", (old, new.replace("18.06", "49.02")))
    assert found == [E.WRONG_TAX_AMOUNT]


def test_a_rate_announced_before_the_lines_is_not_a_tax_summary(check: Checker) -> None:
    currency = "CUX+2:EUR:4'"
    announced = (currency, f"TAX+7+VAT+++:::19+S'\n{currency}")
    assert check.sample("invoic", announced) == []
    # It must not get in the way of the real summary either.
    wrong_total = ("MOA+77:836.57", "MOA+77:900.00")
    assert check.sample("invoic", announced, wrong_total) == [E.WRONG_INVOICE_TOTAL]


def test_enormous_numbers_are_reported_not_crashed_on(check: Checker) -> None:
    nines = "9" * 15
    found = check.sample("orders", ("QTY+21:500", f"QTY+21:{nines}"), ("AAA:0.89", f"AAA:{nines}"))
    assert found == [E.WRONG_LINE_AMOUNT]


# --- Dates ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "accepted"),
    [
        *(("20270228:102", True), ("20270229:102", False), ("20280229:102", False)),
        *(("202701041530:203", True), ("202701042530:203", False), ("202701041560:203", False)),
        *(("270104:101", True), ("271304:101", False), ("040127:2", True), ("310227:2", False)),
        *(("202701041530CET:303", True), ("202701:610", True), ("202713:610", False)),
        *(("20270104-20270110:718", True), ("2027010420270110:718", True)),
        *(("20270110-20270104:718", False), ("20270104:718", False)),
        *(("2027014:102", False), ("2027-104:102", False), ("20271225:102", True)),
        *(("20271226:102", False), ("202701:616", True), ("14:804", True), ("soon", True)),
    ],
)
def test_dates(value: str, accepted: bool, check: Checker) -> None:
    found = check.sample("orders", ("DTM+2:20270104:102", f"DTM+2:{value}"))
    assert found == ([] if accepted else [E.INVALID_DATE])


def test_time_in_the_file_header_is_checked(check: Checker) -> None:
    assert check.sample("orders", ("261225:0930", "261225:2530")) == [E.INVALID_DATE]


# --- Check digits ---------------------------------------------------------------------------


def test_check_digit_method() -> None:
    # Worked by hand: 9x1+5x3+2x1+2x3+0+0+0+0+1x1+0+0+2x3 = 39, so the check digit is 1.
    assert has_valid_check_digit("9522000010021")
    assert not any(has_valid_check_digit(f"952200001002{digit}") for digit in "023456789")
    assert not has_valid_check_digit("")
    assert not has_valid_check_digit("952200001002X")


@pytest.mark.parametrize(
    ("item", "accepted"),
    [
        *(("95220004:EN", False), ("95200002:EN", True), ("09522000010014:EN", True)),
        *(("952200001001:EN", False), ("ABC:EN", False), ("ABC-1:SA", True)),
    ],
)
def test_item_numbers(item: str, accepted: bool, check: Checker) -> None:
    found = check.sample("orders", ("9522000010014:EN", item))
    assert found == ([] if accepted else [E.INVALID_GTIN])


def test_extra_item_numbers_and_delivery_places_are_checked(check: Checker) -> None:
    line = "LIN+1++9522000010014:EN'"
    extra = f"{line}\nPIA+1+X-1:SA+9522000010015:EN'"
    assert check.sample("orders", (line, extra)) == [E.INVALID_GTIN]
    party = "20457+DE'"
    assert check.sample("orders", (party, f"{party}\nLOC+7+123::9'")) == [E.INVALID_GLN]
    assert check.sample("orders", (party, f"{party}\nLOC+7+123::92'")) == []


# --- Lines and quantities -------------------------------------------------------------------


def test_leading_zeros_do_not_hide_a_duplicate(check: Checker) -> None:
    assert check.sample("orders", ("LIN+2+", "LIN+0001+")) == [E.DUPLICATE_LINE_NUMBER]


def test_lines_without_a_number_are_not_duplicates(check: Checker) -> None:
    assert check.sample("orders", ("LIN+1+", "LIN++"), ("LIN+2+", "LIN++")) == []


def test_ordered_quantities_are_read_from_the_order(
    ordered: dict[str, dict[str, Decimal]], directory: Directory
) -> None:
    assert ordered == {
        "PO-2026-1001": {"9522000010014": Decimal(500), "9522000010021": Decimal(120)}
    }
    assert read_ordered_quantities(parse((VALID / "desadv.edi").read_bytes()), directory) == {}


def test_despatch_tolerance_and_split_lines(check: Checker) -> None:
    five_percent = read_rule_settings("rules: {despatched-quantity: {tolerance_percent: 5}}")
    assert check.sample("desadv", ("QTY+12:120", "QTY+12:126"), settings=five_percent) == []
    assert check.sample("desadv", ("QTY+12:120", "QTY+12:127"), settings=five_percent) == [
        E.DESPATCHED_TOO_MUCH
    ]
    # The same item on two lines counts together: 500 + 120 is more than the 500 ordered.
    same_item = ("9522000010021:EN", "9522000010014:EN")
    assert check.sample("desadv", same_item) == [E.DESPATCHED_TOO_MUCH]


def test_an_item_that_was_never_ordered_is_too_much(check: Checker) -> None:
    other_item = ("9522000010021:EN", "ABC-1:SA")
    assert check.sample("desadv", other_item) == [E.DESPATCHED_TOO_MUCH]


def test_despatches_in_one_file_share_what_is_open(check: Checker) -> None:
    """500 are ordered. The first message takes them all, unless it is rejected itself."""
    data = (VALID / "desadv.edi").read_bytes()
    start, end = data.index(b"UNH+"), data.index(b"UNZ+")
    first, tail = data[start:end], data[end:].replace(b"UNZ+1+", b"UNZ+2+")
    second = first.replace(b"UNH+1+", b"UNH+2+").replace(b"UNT+16+1'", b"UNT+16+2'")

    issues = check.data(data[:start] + first + second + tail)
    assert [i.code for i in issues] == [E.DESPATCHED_TOO_MUCH] * 2
    assert {i.position.segment for i in issues} == {29, 31}, "both in the second message"

    refused = first.replace(b"20270103:102", b"20270231:102")
    issues = check.data(data[:start] + refused + second + tail)
    assert [i.code for i in issues] == [E.INVALID_DATE]


def test_order_number_on_the_line_wins(check: Checker) -> None:
    line = "QTY+12:120:PCE'"
    assert check.sample("desadv", (line, "QTY+12:999:PCE'\nRFF+ON:OTHER'")) == []


# --- Settings -------------------------------------------------------------------------------


def test_the_partner_files_are_valid() -> None:
    folder = ROOT / "mappings" / "partners"
    partner_a = read_rule_settings((folder / "partner-a" / "rules.yaml").read_text("utf-8"))
    partner_b = read_rule_settings((folder / "partner-b" / "rules.yaml").read_text("utf-8"))
    assert partner_a == DEFAULT_RULES
    assert partner_b["line-amount"].values == {"tolerance": Decimal("0.05")}
    assert partner_b["line-amount"].severity is Severity.ERROR
    assert partner_b["gtin-check-digit"].severity is Severity.WARNING
    assert partner_b["dates"] == DEFAULT_RULES["dates"]


def test_an_empty_list_of_rules_means_the_defaults() -> None:
    assert read_rule_settings("rules:") == DEFAULT_RULES


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ("rules: {line-amounts: off}", "unknown rules: line-amounts"),
        ("rules: {line-amount: {tolerence: 1}}", "line-amount has no setting tolerence"),
        ("rules: {line-amount: {tolerance: lots}}", "must be a number"),
        ("rules: {line-amount: {tolerance: -1}}", "must be a number"),
        ("rules: {line-amount: {tolerance: .nan}}", "must be a number"),
        ("rules: {dates: {max_days_ahead: 99999999}}", "must be a number"),
        ("rules: {line-amount: maybe}", "must be error, warning or off"),
        ("rules: {line-amount: on}", "must be error, warning or off"),
        ("rules: [line-amount]", "must map rule names"),
        ("rule: {}", "must hold one key"),
        ("", "must hold one key"),
        ("rules: {", "not valid YAML"),
    ],
)
def test_mistakes_in_a_settings_file_are_refused(text: str, problem: str) -> None:
    with pytest.raises(ValueError, match=problem):
        read_rule_settings(text)


def test_the_codes_mean_what_the_rules_assume(directory: Directory) -> None:
    expected = {
        "6063": {"21": "Ordered quantity", "12": "Despatch quantity", "47": "Invoiced quantity"},
        "5025": {
            "203": "Line item amount",
            "79": "Total line items amount",
            "77": "Invoice amount",
            "124": "Tax amount",
            "125": "Taxable amount",
            "176": "Message total duty/tax/fee amount",
        },
        "5125": {"AAA": "Calculation net"},
        "1153": {"ON": "Order number (purchase)"},
        "7143": {
            "EN": "International Article Numbering Association (EAN)",
            "UP": "UPC (Universal product code)",
        },
        "3055": {"9": "EAN (International Article Numbering association)"},
        "0007": {"14": "EAN (European Article Numbering Association)"},
    }
    for element, names in expected.items():
        assert names.items() <= directory.codes[element].items()
