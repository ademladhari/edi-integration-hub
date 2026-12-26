"""Whole files against the official rules. Every file in tests/samples is covered here."""

from pathlib import Path

import pytest

from edi_core import Directory, EdifactSyntaxError, ErrorCode, Issue, parse, validate

SAMPLES = Path(__file__).parents[2] / "samples"
INVALID = SAMPLES / "invalid" / "structure"
ORDER = SAMPLES / "valid" / "messages" / "orders.edi"

E = ErrorCode

# file: (code, CONTRL code, tag, segment number, element, component)
type Expected = tuple[ErrorCode, str, str, int, int | None, int | None]
EXPECTED: dict[str, Expected] = {
    "missing-segment": (E.MISSING_SEGMENT, "13", "UNS", 20, None, None),
    "missing-segment-in-group": (E.MISSING_SEGMENT, "13", "MOA", 24, None, None),
    "wrong-order": (E.WRONG_ORDER, "15", "BGM", 4, None, None),
    "wrong-order-optional-segment": (E.WRONG_ORDER, "15", "FTX", 10, None, None),
    "unknown-segment": (E.UNKNOWN_SEGMENT, "15", "TSR", 10, None, None),
    "too-many-segments": (E.TOO_MANY_SEGMENTS, "35", "CUX", 16, None, None),
    "too-many-groups": (E.TOO_MANY_GROUPS, "36", "CUX", 14, None, None),
    "value-missing": (E.MISSING_ELEMENT, "13", "QTY", 12, 1, 2),
    "element-missing": (E.MISSING_ELEMENT, "13", "NAD", 8, 1, 1),
    "value-too-long": (E.TOO_LONG, "39", "BGM", 3, 2, 1),
    "value-too-short": (E.TOO_SHORT, "40", "UNB", 1, 4, 2),
    "letters-in-number": (E.INVALID_TYPE, "37", "QTY", 12, 1, 2),
    "decimal-mark-not-from-una": (E.INVALID_TYPE, "37", "MOA", 13, 1, 2),
    "digits-in-text": (E.INVALID_TYPE, "37", "UNS", 20, 1, 1),
    "zero-byte": (E.INVALID_CHARACTER, "21", "IMD", 11, 3, 4),
    "unknown-code": (E.UNKNOWN_CODE, "12", "QTY", 12, 1, 1),
    "too-many-components": (E.TOO_MANY_VALUES, "16", "DTM", 5, 1, 4),
    "too-many-elements": (E.TOO_MANY_VALUES, "16", "UNS", 20, 2, None),
    "unsupported-version": (E.UNSUPPORTED_MESSAGE, "17", "UNH", 2, 2, None),
    "unsupported-message": (E.UNSUPPORTED_MESSAGE, "17", "UNH", 2, 2, None),
}


def order_with(old: str, new: str) -> bytes:
    """The valid order with one change and a corrected UNT count."""
    text = ORDER.read_bytes().decode("latin-1")
    assert old in text
    lines = text.replace(old, new, 1).splitlines()
    first = next(i for i, line in enumerate(lines) if line.startswith("UNH"))
    last = next(i for i, line in enumerate(lines) if line.startswith("UNT"))
    lines[last] = f"UNT+{last - first + 1}+1'"
    return "\n".join(lines).encode("latin-1")


def codes_in(data: bytes, directory: Directory) -> list[tuple[ErrorCode, str | None]]:
    return [(issue.code, issue.tag) for issue in validate(parse(data), directory)]


def test_every_sample_has_an_expected_result() -> None:
    assert {path.stem for path in INVALID.glob("*.edi")} == set(EXPECTED)


@pytest.mark.parametrize("name", ["orders", "desadv", "invoic"])
def test_valid_messages_have_no_issues(name: str, directory: Directory) -> None:
    data = (SAMPLES / "valid" / "messages" / f"{name}.edi").read_bytes()
    assert validate(parse(data), directory) == ()


@pytest.mark.parametrize(("name", "expected"), EXPECTED.items(), ids=EXPECTED)
def test_invalid_sample_gives_exactly_its_error(
    name: str, expected: Expected, directory: Directory
) -> None:
    (issue,) = validate(parse((INVALID / f"{name}.edi").read_bytes()), directory)
    assert (
        issue.code,
        issue.syntax_error,
        issue.tag,
        issue.position.segment,
        issue.element,
        issue.component,
    ) == expected


def test_every_code_has_a_sample() -> None:
    codes = list(ErrorCode)
    syntax_codes = codes[codes.index(E.UNSUPPORTED_MESSAGE) : codes.index(E.WRONG_LINE_AMOUNT)]
    assert set(syntax_codes) <= {code for code, *_ in EXPECTED.values()}


@pytest.mark.parametrize(
    "path", sorted((SAMPLES / "invalid" / "envelope").glob("*.edi")), ids=lambda path: path.stem
)
def test_envelope_problems_are_reported_once(path: Path, directory: Directory) -> None:
    """The format check looks at the same headers, and must not repeat what is known."""
    try:
        issues = validate(parse(path.read_bytes()), directory)
    except EdifactSyntaxError:
        return
    service = [issue for issue in issues if (issue.tag or "").startswith("UN") and issue.element]
    places = [(issue.position, issue.element, issue.component) for issue in service]
    assert len(places) == len(set(places))


# --- Numbers --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("number", "valid"),
    [
        *(("500", True), ("0.5", True), ("-112", True), ("2.0", True)),
        *((".5", False), ("2.", False), ("2 500", False), ("2,500,000", False), ("+5", False)),
        ("-1234567890123.45", True),  # 15 digits: the sign and the mark don't count
        ("1234567890123456", False),
    ],
)
def test_numbers_follow_section_10_of_the_syntax_rules(
    number: str, valid: bool, directory: Directory
) -> None:
    escaped = number.replace("+", "?+")
    assert (codes_in(order_with("QTY+21:500", f"QTY+21:{escaped}"), directory) == []) is valid


@pytest.mark.parametrize("mark", [".", ","])
def test_both_decimal_marks_are_allowed_without_una(mark: str, directory: Directory) -> None:
    data = order_with("445.00", f"445{mark}00").replace(b"UNA:+.? '\n", b"")
    assert codes_in(data, directory) == []


def test_una_can_choose_the_comma(directory: Directory) -> None:
    data = ORDER.read_bytes().replace(b"UNA:+.", b"UNA:+,")
    assert set(codes_in(data, directory)) == {(E.INVALID_TYPE, "MOA"), (E.INVALID_TYPE, "PRI")}


# --- Codes ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("qualifiers", "checked"),
    [
        pytest.param("", True, id="no-agency"),
        pytest.param("::6", True, id="un-ece"),
        pytest.param("::9", False, id="another-agency"),
        pytest.param(":XYZ", False, id="another-list"),
    ],
)
def test_codes_from_other_agencies_are_not_judged(
    qualifiers: str, checked: bool, directory: Directory
) -> None:
    found = codes_in(order_with("BGM+220+", f"BGM+YC1{qualifiers}+"), directory)
    assert found == ([(E.UNKNOWN_CODE, "BGM")] if checked else [])


def test_the_agency_code_itself_is_always_checked(directory: Directory) -> None:
    found = codes_in(order_with("BGM+220+", "BGM+220::QQQ+"), directory)
    assert found == [(E.UNKNOWN_CODE, "BGM")]


# --- Structure ------------------------------------------------------------------------------


def test_one_overfull_place_is_reported_once_and_the_rest_still_checked(
    directory: Directory,
) -> None:
    dates = "DTM+2:20270104:102'\n"
    data = order_with(dates, dates * 40).replace(b"QTY+21:120", b"QTY+21:1X0")
    assert codes_in(data, directory) == [(E.TOO_MANY_SEGMENTS, "DTM"), (E.INVALID_TYPE, "QTY")]


def test_a_message_without_unt_is_checked_to_its_end(directory: Directory) -> None:
    data = order_with("UNS+S'\nMOA+79:703.00'\nCNT+2:2'\n", "")
    data = b"\n".join(line for line in data.splitlines() if not line.startswith(b"UNT"))
    assert sorted(codes_in(data, directory)) == [
        (E.MISSING_SEGMENT, "UNS"),
        (E.MISSING_TRAILER, "UNT"),
    ]


def test_issues_come_in_file_order(directory: Directory) -> None:
    data = order_with("BGM+220+", "BGM+QQQ+").replace(b"UNT+22+1", b"UNT+99+1")
    issues: tuple[Issue, ...] = validate(parse(data.replace(b"0930", b"930")), directory)
    assert [issue.tag for issue in issues] == ["UNB", "BGM", "UNT"]


def test_trailing_empty_values_are_tolerated(directory: Directory) -> None:
    assert codes_in(order_with("UNS+S'", "UNS+S+++'"), directory) == []
    assert codes_in(order_with("CNT+2:2'", "CNT+2:2:::'"), directory) == []
