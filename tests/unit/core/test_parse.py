"""Reading files into the tree: separators, escapes, line breaks, text, structure, errors.

Segment contents here only exercise the syntax. They are not realistic business messages.
"""

import pytest

from edi_core import (
    EdifactSyntaxError,
    Element,
    Position,
    Segment,
    ServiceChars,
    SyntaxErrorCode,
    parse,
)

UNB = b"UNB+UNOC:3+SENDER+RECEIVER+261225:1200+REF1'"
UNZ = b"UNZ+1+REF1'"


def wrap(body: bytes) -> bytes:
    """The body as the content of one message in one interchange."""
    return UNB + b"UNH+1+ORDERS:D:96A:UN'" + body + b"UNT+3+1'" + UNZ


def only_segment(data: bytes) -> Segment:
    (message,) = parse(data).messages
    (segment,) = message.body
    return segment


def values(segment: Segment) -> list[tuple[str, ...]]:
    return [element.components for element in segment.elements]


def error_from(data: bytes) -> EdifactSyntaxError:
    with pytest.raises(EdifactSyntaxError) as caught:
        parse(data)
    return caught.value


# --- Separators -----------------------------------------------------------------------------


def test_default_separators_apply_without_una() -> None:
    interchange = parse(wrap(b"XYZ+A:B+C'"))
    assert not interchange.has_una
    assert interchange.service_chars == ServiceChars(":", "+", ".", "?", " ", "'")
    assert values(only_segment(wrap(b"XYZ+A:B+C'"))) == [("A", "B"), ("C",)]


def test_una_replaces_every_separator() -> None:
    data = (
        b"UNA|*,! ~UNB*UNOC|3*SENDER*RECEIVER*261225|1200*REF1~"
        b"UNH*1*ORDERS|D|96A|UN~XYZ*A|B*1+1:2'*!**!!~UNT*3*1~UNZ*1*REF1~"
    )
    interchange = parse(data)
    assert interchange.has_una
    assert interchange.service_chars == ServiceChars("|", "*", ",", "!", " ", "~")
    assert values(only_segment(data)) == [("A", "B"), ("1+1:2'",), ("*",), ("!",)]


def test_line_feed_can_be_the_terminator() -> None:
    data = b"UNA:+.? \n" + wrap(b"XYZ+A'").replace(b"'", b"\n")
    assert values(only_segment(data)) == [("A",)]
    assert only_segment(data).position.line == 4


def test_blank_release_in_una_switches_escaping_off() -> None:
    data = b"UNA:+.  '" + wrap(b"XYZ+WHAT?+B'")
    assert parse(data).service_chars.release is None
    assert values(only_segment(data)) == [("WHAT?",), ("B",)]


@pytest.mark.parametrize(
    "una",
    [
        pytest.param(b"UNA:+.", id="too-short"),
        pytest.param(b"UNA\xe9+.? '", id="not-ascii"),
        pytest.param(b"UNA +.? '", id="space-as-separator"),
        pytest.param(b"UNA:A.? '", id="letter-as-separator"),
        pytest.param(b"UNA:+.7 '", id="digit-as-release"),
        pytest.param(b"UNA++.? '", id="same-character-twice"),
        pytest.param(b"UNA:+.' '", id="release-equals-terminator"),
    ],
)
def test_bad_una_is_reported(una: bytes) -> None:
    error = error_from(una + (UNB + UNZ if len(una) == 9 else b""))
    assert error.code is SyntaxErrorCode.INVALID_UNA


# --- Release character ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        pytest.param(b"10?+10=20", [("10+10=20",)], id="element-separator"),
        pytest.param(b"A?:B:C", [("A:B", "C")], id="component-separator"),
        pytest.param(b"O?'BRIEN", [("O'BRIEN",)], id="terminator"),
        pytest.param(b"WHY??", [("WHY?",)], id="release-itself"),
        pytest.param(b"WHY??+B", [("WHY?",), ("B",)], id="escaped-release-before-separator"),
        pytest.param(b"A???+B", [("A?+B",)], id="release-then-escaped-separator"),
        pytest.param(b"?A", [("A",)], id="needless-escape"),
    ],
)
def test_escaped_characters_are_data(raw: bytes, expected: list[tuple[str, ...]]) -> None:
    assert values(only_segment(wrap(b"XYZ+" + raw + b"'"))) == expected


# --- Empty values ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        pytest.param(b"XYZ'", [], id="tag-only"),
        pytest.param(b"XYZ+'", [("",)], id="one-empty-element"),
        pytest.param(b"XYZ+A++C'", [("A",), ("",), ("C",)], id="empty-in-the-middle"),
        pytest.param(b"XYZ+A++'", [("A",), ("",), ("",)], id="trailing-empty-elements"),
        pytest.param(b"XYZ+A::C:'", [("A", "", "C", "")], id="empty-components"),
    ],
)
def test_empty_values_are_kept(raw: bytes, expected: list[tuple[str, ...]]) -> None:
    assert values(only_segment(wrap(raw))) == expected


def test_value_counts_from_one_and_is_empty_when_absent() -> None:
    segment = only_segment(wrap(b"XYZ+A:B+C'"))
    assert (segment.value(1), segment.value(1, 2), segment.value(2)) == ("A", "B", "C")
    assert (segment.value(1, 3), segment.value(9)) == ("", "")
    with pytest.raises(ValueError, match="count from 1"):
        segment.value(0)


# --- Line breaks, BOM and positions ---------------------------------------------------------


@pytest.mark.parametrize("bom", [b"", b"\xef\xbb\xbf"], ids=["no-bom", "bom"])
@pytest.mark.parametrize("una", [b"", b"UNA:+.? '"], ids=["no-una", "una"])
@pytest.mark.parametrize("newline", [b"", b"\n", b"\r\n"], ids=["none", "lf", "crlf"])
def test_line_breaks_and_bom_change_positions_only(bom: bytes, una: bytes, newline: bytes) -> None:
    plain = wrap(b"XYZ+A'")
    data = bom + (una + plain).replace(b"'", b"'" + newline)
    interchange = parse(data)
    assert interchange.messages == parse(plain).messages

    segments = [interchange.header, *interchange.messages[0].segments, interchange.trailer]
    first_line = 2 if una and newline else 1
    for index, segment in enumerate(segments):
        assert segment is not None
        assert segment.position == Position(
            segment=index + 1,
            line=first_line + index if newline else 1,
            offset=data.index(segment.tag.encode()),
        )


def test_line_break_inside_a_value_is_data_and_still_counted() -> None:
    interchange = parse(wrap(b"XYZ+A\r\nB'\n"))
    (message,) = interchange.messages
    assert message.body[0].value(1) == "A\r\nB"
    assert message.trailer is not None
    assert message.trailer.position.line == 3


# --- Character sets -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("charset", "encoding", "text"),
    [
        ("UNOA", "ascii", "PLAIN"),
        ("UNOC", "iso8859-1", "Müller"),
        ("UNOD", "iso8859-2", "Łódź"),
        ("UNOE", "iso8859-5", "Привет"),
        ("UNOF", "iso8859-7", "Αθήνα"),
        ("UNOW", "utf-8", "Łódź 東京"),
        ("UNOY", "utf-8", "Łódź 東京"),
    ],
)
def test_text_is_decoded_with_the_set_named_in_unb(charset: str, encoding: str, text: str) -> None:
    data = wrap(b"XYZ+" + text.encode(encoding) + b"'").replace(b"UNOC", charset.encode())
    assert parse(data).charset == charset
    assert only_segment(data).value(1) == text


def test_byte_outside_the_character_set_is_reported() -> None:
    error = error_from(wrap(b"XYZ+OK+M\xfcller'").replace(b"UNOC", b"UNOB"))
    assert error.code is SyntaxErrorCode.INVALID_CHARACTER
    assert "XYZ element 2 holds byte 0xFC" in error.message
    assert error.position.segment == 3


# --- Tree -----------------------------------------------------------------------------------


def test_groups_hold_their_messages() -> None:
    interchange = parse(
        UNB + b"UNG+ORDERS'UNH+1'UNT+2+1'UNH+2'UNT+2+2'UNE+2'UNG+INVOIC'UNH+3'UNT+2+3'UNE+1'" + UNZ
    )
    assert [len(group.messages) for group in interchange.groups] == [2, 1]
    assert [message.header.value(1) for message in interchange.messages] == ["1", "2", "3"]
    assert all(group.trailer for group in interchange.groups)


def test_missing_trailers_are_left_for_the_envelope_checks() -> None:
    interchange = parse(UNB + b"UNG+A'UNH+1'XYZ+A'UNH+2'UNG+B'UNH+3'")
    assert interchange.trailer is None
    assert [group.trailer for group in interchange.groups] == [None, None]
    assert [message.trailer for message in interchange.messages] == [None, None, None]
    assert [len(message.segments) for message in interchange.messages] == [2, 1, 1]


def test_equal_content_is_equal_wherever_it_sits() -> None:
    here = Segment("XYZ", (Element(("A",)),), Position(1, 1, 0))
    there = Segment("XYZ", (Element(("A",)),), Position(9, 9, 99))
    assert here == there


# --- Errors ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("data", "code", "segment"),
    [
        pytest.param(b"", SyntaxErrorCode.EMPTY_FILE, 1, id="empty"),
        pytest.param(b"\r\n \n", SyntaxErrorCode.EMPTY_FILE, 1, id="only-blanks"),
        pytest.param(b"UNA:+.? '", SyntaxErrorCode.EMPTY_FILE, 1, id="only-una"),
        pytest.param(b"UNH+1'", SyntaxErrorCode.MISSING_UNB, 1, id="no-unb"),
        pytest.param(b"UNB'", SyntaxErrorCode.UNSUPPORTED_CHARSET, 1, id="no-charset"),
        pytest.param(b"UNB+UNOX:3'", SyntaxErrorCode.UNSUPPORTED_CHARSET, 1, id="iso-2022"),
        pytest.param(b"UNB+\xff'", SyntaxErrorCode.UNSUPPORTED_CHARSET, 1, id="charset-garbage"),
        pytest.param(UNB + b"UNZ+0", SyntaxErrorCode.UNTERMINATED_SEGMENT, 2, id="cut-off"),
        pytest.param(UNB + b"UNZ+0?'", SyntaxErrorCode.UNTERMINATED_SEGMENT, 2, id="escaped-end"),
        pytest.param(UNB + b"UNZ+0?", SyntaxErrorCode.UNTERMINATED_SEGMENT, 2, id="release-last"),
        pytest.param(UNB + b"'", SyntaxErrorCode.INVALID_TAG, 2, id="empty-segment"),
        pytest.param(UNB + b"xyz+A'", SyntaxErrorCode.INVALID_TAG, 2, id="lower-case-tag"),
        pytest.param(UNB + b"XYZ:1+A'", SyntaxErrorCode.INVALID_TAG, 2, id="tag-with-component"),
        pytest.param(UNB + b"XYZ+A'", SyntaxErrorCode.MISPLACED_SEGMENT, 2, id="outside-message"),
        pytest.param(UNB + b"UNT+1'", SyntaxErrorCode.MISPLACED_SEGMENT, 2, id="unt-without-unh"),
        pytest.param(UNB + b"UNE+1'", SyntaxErrorCode.MISPLACED_SEGMENT, 2, id="une-without-ung"),
        pytest.param(UNB + UNB, SyntaxErrorCode.MISPLACED_SEGMENT, 2, id="second-unb"),
        pytest.param(UNB + UNZ + UNB, SyntaxErrorCode.MISPLACED_SEGMENT, 3, id="unb-after-unz"),
        pytest.param(UNB + UNZ + b"UNH+1'", SyntaxErrorCode.MISPLACED_SEGMENT, 3, id="after-unz"),
        pytest.param(UNB + UNZ + UNZ, SyntaxErrorCode.MISPLACED_SEGMENT, 3, id="second-unz"),
    ],
)
def test_unreadable_files_give_a_code_and_a_place(
    data: bytes, code: SyntaxErrorCode, segment: int
) -> None:
    error = error_from(data)
    assert (error.code, error.position.segment) == (code, segment)


def test_error_text_names_code_and_position() -> None:
    error = error_from(UNB + b"\nXYZ+A'")
    assert str(error) == (
        f"MISPLACED_SEGMENT: XYZ is outside any message (segment 2, line 2, byte {len(UNB) + 1})"
    )
