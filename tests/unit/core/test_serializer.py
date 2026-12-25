"""Writing trees back to EDIFACT, and what comes back when the result is read again."""

import warnings
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from pydifact.parser import Parser

from edi_core import (
    Element,
    FunctionalGroup,
    Interchange,
    Message,
    Segment,
    SerializeError,
    ServiceChars,
    parse,
    serialize,
)
from edi_core.charsets import PYTHON_CODECS

VALID = sorted((Path(__file__).parents[2] / "samples" / "valid").rglob("*.edi"))
UNB = Segment.build("UNB", ("UNOC", "3"), "A", "B", ("261225", "1200"), "REF1")
UNH = Segment.build("UNH", "1", ("ORDERS", "D", "96A", "UN"))


def interchange(*body: Segment, chars: ServiceChars | None = None) -> Interchange:
    """One message in one file, with deliberately empty trailers."""
    message = Message(UNH, body, None)
    return Interchange(chars or ServiceChars(), False, "UNOC", UNB, (message,), None)


def written(*body: Segment, chars: ServiceChars | None = None) -> str:
    text = serialize(interchange(*body, chars=chars)).decode("latin-1")
    return text.split("ORDERS:D:96A:UN'")[-1].split("UNT+")[0]


# --- Round trip -----------------------------------------------------------------------------

SERVICE_TAGS = {"UNA", "UNB", "UNZ", "UNG", "UNE", "UNH", "UNT"}
TAGS = st.from_regex(r"[A-Z][A-Z0-9]{2}", fullmatch=True).filter(lambda t: t not in SERVICE_TAGS)
SEPARATORS = st.lists(
    st.sampled_from("!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~\x1c\x1d\x1f\n"),
    min_size=5,
    max_size=5,
    unique=True,
)


def elements(codec: str) -> st.SearchStrategy[tuple[Element, ...]]:
    """Elements without empty values at the end, which is the form the writer gives them."""
    text = st.text(st.characters(codec=codec), max_size=8)

    def trim(values: list[str]) -> Element:
        while len(values) > 1 and not values[-1]:
            values = values[:-1]
        return Element(tuple(values))

    def drop_empty_end(made: list[Element]) -> tuple[Element, ...]:
        while made and made[-1] == Element(("",)):
            made = made[:-1]
        return tuple(made)

    element = st.lists(text, min_size=1, max_size=4).map(trim)
    return st.lists(element, max_size=5).map(drop_empty_end)


@st.composite
def interchanges(draw: st.DrawFn) -> Interchange:
    charset = draw(st.sampled_from(sorted(PYTHON_CODECS)))
    values = elements(PYTHON_CODECS[charset])

    def segment(tag: str, *first: str) -> Segment:
        return Segment(tag, (*Segment.build(tag, *first).elements,), UNB.position)

    def message(number: int) -> Message:
        bodies = st.lists(st.tuples(TAGS, values), max_size=4)
        body = tuple(Segment(tag, made, UNB.position) for tag, made in draw(bodies))
        return Message(
            segment("UNH", str(number)), body, segment("UNT", str(len(body) + 2), str(number))
        )

    content: tuple[Message | FunctionalGroup, ...]
    counts = draw(st.lists(st.integers(1, 2), min_size=1, max_size=2))
    if draw(st.booleans()):
        content = tuple(
            FunctionalGroup(
                segment("UNG", "T", "S", "R", "D", f"G{index}"),
                tuple(message(number) for number in range(1, count + 1)),
                segment("UNE", str(count), f"G{index}"),
            )
            for index, count in enumerate(counts)
        )
    else:
        content = tuple(message(number) for number in range(1, sum(counts) + 1))
    component, element, decimal, release, terminator = draw(SEPARATORS)
    return Interchange(
        ServiceChars(component, element, decimal, release, " ", terminator),
        True,
        charset,
        Segment.build("UNB", (charset, "3"), "A", "B", "D", "REF"),
        content,
        segment("UNZ", str(len(content)), "REF"),
    )


@settings(max_examples=1000, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(interchanges(), st.booleans())
def test_what_is_written_is_read_back_unchanged(tree: Interchange, line_breaks: bool) -> None:
    assert parse(serialize(tree, line_breaks)) == tree


@pytest.mark.parametrize("path", VALID, ids=lambda path: path.stem)
def test_valid_samples_are_written_back_byte_for_byte(path: Path) -> None:
    data = path.read_bytes()
    assert serialize(parse(data), line_breaks=True) == data


# --- Second opinion -------------------------------------------------------------------------


def read_with_pydifact(text: str) -> list[tuple[str, list[list[str]]]]:
    """Tags and values as pydifact, an independent parser, sees them."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # it has no directory files for syntax version 3
        segments = list(Parser().parse(text))
    return [
        (str(s.tag), [[e] if isinstance(e, str) else list(e) for e in s.elements])
        for s in segments
        if s.tag != "UNA"
    ]


@pytest.mark.parametrize("path", VALID, ids=lambda path: path.stem)
def test_pydifact_reads_the_same_values(path: Path) -> None:
    data = path.read_bytes()
    tree = parse(data)
    segments = [tree.header]
    for item in tree.content:
        grouped = isinstance(item, FunctionalGroup)
        messages = item.messages if isinstance(item, FunctionalGroup) else (item,)
        segments += [item.header] if grouped else []
        segments += [segment for message in messages for segment in message.segments]
        segments += [item.trailer] if grouped and item.trailer else []
    segments += [tree.trailer] if tree.trailer else []
    ours = [(s.tag, [list(element.components) for element in s.elements]) for s in segments]
    assert read_with_pydifact(data.decode(PYTHON_CODECS[tree.charset])) == ours


# --- Details --------------------------------------------------------------------------------


def test_counts_and_references_are_filled_in() -> None:
    text = serialize(interchange(Segment.build("XYZ", "1"), Segment.build("XYZ", "2"))).decode()
    assert text.endswith("XYZ+1'XYZ+2'UNT+4+1'UNZ+1+REF1'")


def test_wrong_counts_are_corrected() -> None:
    data = b"UNB+UNOC:3+A+B+D+R'UNG+T+S+R+D+G1'UNH+7'XYZ'UNT+99+0'UNE+5+X'UNZ+8+Y'"
    assert serialize(parse(data)).endswith(b"UNH+7'XYZ'UNT+3+7'UNE+1+G1'UNZ+1+R'")


def test_special_characters_are_escaped() -> None:
    assert written(Segment.build("XYZ", ("10+10=20", "WHY?"), "O'BRIEN:")) == (
        "XYZ+10?+10=20:WHY??+O?'BRIEN?:'"
    )


def test_empty_values_are_kept_inside_and_dropped_at_the_end() -> None:
    assert written(Segment.build("XYZ", "", ("A", "", "C", ""), "", ("", ""))) == "XYZ++A::C'"
    assert written(Segment.build("XYZ", ())) == "XYZ'"


def test_una_is_written_only_when_needed() -> None:
    assert serialize(interchange()).startswith(b"UNB")
    comma = ServiceChars(decimal=",")
    assert serialize(interchange(chars=comma)).startswith(b"UNA:+,? 'UNB")
    no_release = ServiceChars(release=None)
    assert serialize(interchange(chars=no_release)).startswith(b"UNA:+.  'UNB")


@pytest.mark.parametrize(
    ("segment", "chars", "problem"),
    [
        (Segment.build("XYZ", "東京"), None, "can't be written in character set UNOC"),
        (Segment.build("xyz"), None, "is not a segment tag"),
        (Segment.build("XYZ", "A+B"), ServiceChars(release=None), "holds a separator"),
    ],
)
def test_what_cannot_be_written_is_refused(
    segment: Segment, chars: ServiceChars | None, problem: str
) -> None:
    with pytest.raises(SerializeError, match=problem):
        serialize(interchange(segment, chars=chars))
