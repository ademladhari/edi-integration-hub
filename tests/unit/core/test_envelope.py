"""Header and trailer checks. Every file in tests/samples/*/envelope is covered here."""

from pathlib import Path

import pytest

from edi_core import EdifactSyntaxError, ErrorCode, Issue, check_envelope, parse
from edi_core.errors import CONTRL_CODES

SAMPLES = Path(__file__).parents[2] / "samples"
VALID = sorted((SAMPLES / "valid" / "envelope").glob("*.edi"))
INVALID = SAMPLES / "invalid" / "envelope"

E = ErrorCode

# file: (code, CONTRL code, tag, segment number, element, component)
type Expected = tuple[ErrorCode, str, str, int, int | None, int | None]
EXPECTED: dict[str, Expected] = {
    "interchange-sender-missing": (E.MISSING_ELEMENT, "13", "UNB", 1, 2, 1),
    "interchange-recipient-missing": (E.MISSING_ELEMENT, "13", "UNB", 1, 3, 1),
    "interchange-date-missing": (E.MISSING_ELEMENT, "13", "UNB", 1, 4, 1),
    "interchange-time-missing": (E.MISSING_ELEMENT, "13", "UNB", 1, 4, 2),
    "interchange-reference-missing": (E.MISSING_ELEMENT, "13", "UNB", 1, 5, 1),
    "interchange-version-missing": (E.MISSING_ELEMENT, "13", "UNB", 1, 1, 2),
    "interchange-version-unsupported": (E.UNSUPPORTED_SYNTAX_VERSION, "2", "UNB", 1, 1, 2),
    "interchange-empty": (E.NO_MESSAGES, "32", "UNB", 1, None, None),
    "interchange-trailer-missing": (E.MISSING_TRAILER, "13", "UNZ", 1, None, None),
    "interchange-count-wrong": (E.COUNT_MISMATCH, "29", "UNZ", 8, 1, 1),
    "interchange-count-not-a-number": (E.INVALID_COUNT, "12", "UNZ", 5, 1, 1),
    "interchange-count-missing": (E.MISSING_ELEMENT, "13", "UNZ", 5, 1, 1),
    "interchange-reference-differs": (E.REFERENCE_MISMATCH, "28", "UNZ", 5, 2, 1),
    "interchange-header-missing": (E.MISSING_UNB, "13", "UNB", 1, None, None),
    "interchange-second-in-file": (E.MISPLACED_SEGMENT, "33", "UNB", 6, None, None),
    "groups-and-messages-mixed": (E.GROUPS_AND_MESSAGES_MIXED, "30", "UNB", 1, None, None),
    "group-reference-missing": (E.MISSING_ELEMENT, "13", "UNG", 2, 5, 1),
    "group-empty": (E.NO_MESSAGES, "32", "UNG", 10, None, None),
    "group-trailer-missing": (E.MISSING_TRAILER, "13", "UNE", 2, None, None),
    "group-count-wrong": (E.COUNT_MISMATCH, "29", "UNE", 9, 1, 1),
    "group-reference-differs": (E.REFERENCE_MISMATCH, "28", "UNE", 9, 2, 1),
    "group-trailer-without-header": (E.MISPLACED_SEGMENT, "33", "UNE", 5, None, None),
    "message-reference-missing": (E.MISSING_ELEMENT, "13", "UNH", 2, 1, 1),
    "message-type-missing": (E.MISSING_ELEMENT, "13", "UNH", 2, 2, 1),
    "message-reference-duplicate": (E.DUPLICATE_REFERENCE, "26", "UNH", 5, 1, 1),
    "message-trailer-missing": (E.MISSING_TRAILER, "13", "UNT", 2, None, None),
    "message-count-wrong": (E.COUNT_MISMATCH, "29", "UNT", 4, 1, 1),
    "message-count-too-long": (E.INVALID_COUNT, "12", "UNT", 4, 1, 1),
    "message-reference-differs": (E.REFERENCE_MISMATCH, "28", "UNT", 4, 2, 1),
    "message-trailer-without-header": (E.MISPLACED_SEGMENT, "33", "UNT", 2, None, None),
    "segment-outside-message": (E.MISPLACED_SEGMENT, "33", "BGM", 5, None, None),
}


def issues_in(data: bytes) -> tuple[Issue, ...]:
    """What a partner would be told: the reason the file is unreadable, or all its issues."""
    try:
        return check_envelope(parse(data))
    except EdifactSyntaxError as error:
        return (error.issue,)


def test_every_sample_has_an_expected_result() -> None:
    assert len(VALID) == 4
    assert {path.stem for path in INVALID.glob("*.edi")} == set(EXPECTED)


@pytest.mark.parametrize("path", VALID, ids=lambda path: path.stem)
def test_valid_samples_have_no_issues(path: Path) -> None:
    assert issues_in(path.read_bytes()) == ()


@pytest.mark.parametrize(("name", "expected"), EXPECTED.items(), ids=EXPECTED)
def test_invalid_sample_gives_exactly_its_error(name: str, expected: Expected) -> None:
    (issue,) = issues_in((INVALID / f"{name}.edi").read_bytes())
    assert (
        issue.code,
        issue.syntax_error,
        issue.tag,
        issue.position.segment,
        issue.element,
        issue.component,
    ) == expected


def test_every_code_has_a_contrl_code() -> None:
    assert set(CONTRL_CODES) == set(ErrorCode)


def test_every_envelope_code_has_a_sample() -> None:
    codes = list(ErrorCode)
    first = codes.index(ErrorCode.UNSUPPORTED_SYNTAX_VERSION)
    envelope_codes = codes[first : codes.index(ErrorCode.UNSUPPORTED_MESSAGE)]
    assert set(envelope_codes) <= {expected[0] for expected in EXPECTED.values()}


def test_all_problems_are_reported_together_in_file_order() -> None:
    issues = issues_in(b"UNB+UNOC:3++HUB+261225:1200+REF1'UNH+1+ORDERS:D:96A:UN'UNT+5+7'UNZ+2+X'")
    assert [(issue.tag, issue.code) for issue in issues] == [
        ("UNB", ErrorCode.MISSING_ELEMENT),
        ("UNT", ErrorCode.COUNT_MISMATCH),
        ("UNT", ErrorCode.REFERENCE_MISMATCH),
        ("UNZ", ErrorCode.COUNT_MISMATCH),
        ("UNZ", ErrorCode.REFERENCE_MISMATCH),
    ]


def test_messages_name_the_numbers_and_the_reference() -> None:
    count = issues_in((INVALID / "message-count-wrong.edi").read_bytes())[0]
    assert str(count) == (
        "COUNT_MISMATCH: UNT counts 9 segments, but there are 3 (segment 4, line 4, byte 87)"
    )
    reference = issues_in((INVALID / "interchange-reference-differs.edi").read_bytes())[0]
    assert reference.message == "UNZ repeats reference 'REF0002', but UNB has 'REF0001'"


def test_leading_zeros_in_a_count_are_fine() -> None:
    data = (SAMPLES / "valid" / "envelope" / "one-message.edi").read_bytes()
    assert issues_in(data.replace(b"UNT+3+", b"UNT+000003+")) == ()


def test_a_blank_value_counts_as_missing() -> None:
    data = (SAMPLES / "valid" / "envelope" / "one-message.edi").read_bytes()
    (issue,) = issues_in(data.replace(b"PARTNER-A", b"   "))
    assert (issue.code, issue.element) == (ErrorCode.MISSING_ELEMENT, 2)


def test_every_header_and_trailer_value_is_required() -> None:
    """The sample holds only mandatory values, so blanking any one of them must be reported."""
    lines = (SAMPLES / "valid" / "envelope" / "two-groups.edi").read_text("ascii").splitlines()
    checked = 0
    for index, line in enumerate(lines):
        tag, *elements = line.rstrip("'").split("+")
        if tag == "BGM":
            continue
        for number, element in enumerate(elements, start=1):
            components = element.split(":")
            for position in range(1, len(components) + 1):
                if (tag, number, position) == ("UNB", 1, 1):
                    continue  # without a character set the file can't be read at all
                blanked = [*components[: position - 1], "", *components[position:]]
                changed = [tag, *elements[: number - 1], ":".join(blanked), *elements[number:]]
                data = "\n".join([*lines[:index], "+".join(changed) + "'", *lines[index + 1 :]])
                (issue,) = issues_in(data.encode())
                found = (issue.code, issue.tag, issue.position.line, issue.element, issue.component)
                assert found == (E.MISSING_ELEMENT, tag, index + 1, number, position)
                checked += 1
    assert checked == 6 + 2 * 9 + 3 * (5 + 2) + 2 * 2 + 2


def test_messages_inside_groups_are_checked_too() -> None:
    data = (SAMPLES / "valid" / "envelope" / "two-groups.edi").read_bytes()
    (issue,) = issues_in(data.replace(b"UNT+3+2'", b"UNT+4+2'"))
    assert (issue.code, issue.tag, issue.position.segment) == (E.COUNT_MISMATCH, "UNT", 8)
