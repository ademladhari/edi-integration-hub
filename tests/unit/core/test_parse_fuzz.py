"""Property tests: whatever the bytes, parse gives a tree or an EdifactSyntaxError."""

import contextlib
from datetime import date, datetime
from pathlib import Path

from hypothesis import example, given
from hypothesis import strategies as st

from edi_core import (
    DEFAULT_RULES,
    AcknowledgementError,
    Directory,
    EdifactSyntaxError,
    Interchange,
    acknowledge,
    check_business_rules,
    load_directory,
    parse,
    read_ordered_quantities,
    validate,
)

ROOT = Path(__file__).parents[3]
TODAY = date(2026, 12, 25)
DIRECTORY: Directory = load_directory(ROOT / "specs")
MESSAGES = ROOT / "tests" / "samples" / "valid" / "messages"
ORDER, DESPATCH, INVOICE = (
    (MESSAGES / f"{name}.edi").read_bytes() for name in ("orders", "desadv", "invoic")
)
ORDERED = read_ordered_quantities(parse(ORDER), DIRECTORY)

SAMPLE = (
    b"UNA:+.? '\r\nUNB+UNOY:3+SENDER+RECEIVER+261225:1200+REF1'\r\n"
    b"UNG+ORDERS'\r\nUNH+1+ORDERS:D:96A:UN'\r\nXYZ+A?+B:C++\xc5\x81?''\r\nUNT+3+1'\r\n"
    b"UNE+1'\r\nUNZ+1+REF1'\r\n"
)

# Pieces that get past the first checks far more often than plain random bytes do.
PIECES = st.sampled_from(
    [
        *(b"UNA:+.? '", b"UNB+UNOC:3'", b"UNB+UNOY'", b"UNG'", b"UNH+1'", b"XYZ+A:B'", b"UNT+1'"),
        *(b"UNE'", b"UNZ'", b"'", b"+", b":", b"?", b"\r\n", b"\xff", b"\xef\xbb\xbf"),
    ]
)


def check(data: bytes) -> None:
    """Any exception other than EdifactSyntaxError escapes and fails the test."""
    try:
        interchange = parse(data)
    except EdifactSyntaxError as error:
        position = error.issue.position
    else:
        assert_positions(interchange, data)
        issues = validate(interchange, DIRECTORY)
        issues += check_business_rules(interchange, DIRECTORY, DEFAULT_RULES, TODAY, ORDERED)
        with contextlib.suppress(AcknowledgementError):
            acknowledge(interchange, issues, DIRECTORY, "ACK1", datetime(2026, 12, 25, 10, 0))
        position = interchange.header.position
    assert position.segment >= 1
    assert position.line >= 1
    assert 0 <= position.offset <= len(data)


def assert_positions(interchange: Interchange, data: bytes) -> None:
    """Every segment starts where its position says it does."""
    segments = [interchange.header]
    segments += [segment for message in interchange.messages for segment in message.segments]
    for segment in segments:
        assert data.startswith(segment.tag.encode(), segment.position.offset)


@given(st.binary(max_size=300))
@example(b"")
@example(b"UNA")
def test_random_bytes_never_crash(data: bytes) -> None:
    check(data)


@given(st.lists(st.one_of(PIECES, st.binary(max_size=4)), max_size=25))
def test_random_mix_of_edifact_pieces_never_crashes(pieces: list[bytes]) -> None:
    check(b"".join(pieces))


@given(st.integers(0, len(SAMPLE)), st.integers(0, 12), st.binary(max_size=6))
def test_damaged_sample_never_crashes(start: int, removed: int, inserted: bytes) -> None:
    check(SAMPLE[:start] + inserted + SAMPLE[start + removed :])


@given(
    st.sampled_from([ORDER, DESPATCH, INVOICE]),
    st.integers(0, 1200),
    st.integers(0, 40),
    st.one_of(st.binary(max_size=12), st.text("0123456789+:'?-.,A", max_size=20).map(str.encode)),
)
def test_damaged_document_never_crashes(
    data: bytes, start: int, removed: int, inserted: bytes
) -> None:
    check(data[:start] + inserted + data[start + removed :])


TEXT = st.text(st.characters(codec="utf-8"), max_size=8)
SEPARATORS = st.lists(
    st.sampled_from("!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~\x1c\x1d\x1f"),
    min_size=5,
    max_size=5,
    unique=True,
)


@given(SEPARATORS, st.lists(st.lists(TEXT, min_size=1, max_size=4), max_size=4))
def test_escaped_text_comes_back_unchanged(chars: list[str], elements: list[list[str]]) -> None:
    component, element, decimal, release, terminator = chars

    def escape(value: str) -> str:
        special = {component, element, release, terminator}
        return "".join(release + char if char in special else char for char in value)

    def segment(tag: str, *parts: str) -> str:
        return element.join([tag, *parts]) + terminator

    body = [component.join(escape(value) for value in parts) for parts in elements]
    text = (
        f"UNA{component}{element}{decimal}{release} {terminator}"
        + segment("UNB", "UNOY")
        + segment("UNH", "1")
        + segment("XYZ", *body)
        + segment("UNT", "3", "1")
        + segment("UNZ", "1")
    )
    (message,) = parse(text.encode()).messages
    assert [list(item.components) for item in message.body[0].elements] == elements
