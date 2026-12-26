"""The original file behind a message, with official names, for showing beside the JSON."""

from pydantic import BaseModel

from edi_core import Directory, EdifactSyntaxError, Segment, describe, escape, parse

MAX_TEXT = 200_000  # characters of a file that can't be parsed


class Value(BaseModel):
    ref: str
    name: str
    raw: str
    """As it is in the file, with escape characters."""
    meaning: str


class SegmentView(BaseModel):
    number: int
    """In the file, counting from 1. An issue names the same number."""
    line: int
    tag: str
    name: str
    elements: list[list[Value]]


class Content(BaseModel):
    """Either segments, or the plain text if the file can't be parsed."""

    segments: list[SegmentView] = []
    text: str | None = None
    component_separator: str = ":"
    element_separator: str = "+"
    terminator: str = "'"


def read_content(data: bytes, position: int, directory: Directory) -> Content:
    """The segments of one message, between the file's first and last segment."""
    try:
        interchange = parse(data)
    except EdifactSyntaxError:
        # Latin-1 has a character for every byte, so positions in the text stay the same.
        return Content(text=data[:MAX_TEXT].decode("latin-1"))
    chars = interchange.service_chars
    messages = interchange.messages
    segments = [interchange.header]
    if position <= len(messages):
        message = messages[position - 1]
        segments += message.segments
    if interchange.trailer:
        segments.append(interchange.trailer)

    def view(segment: Segment) -> SegmentView:
        described = describe(segment, directory)
        return SegmentView(
            number=segment.position.segment,
            line=segment.position.line,
            tag=segment.tag,
            name=described.name,
            elements=[
                [
                    Value(
                        ref=value.ref,
                        name=value.name,
                        raw=escape(value.value, chars),
                        meaning=value.meaning,
                    )
                    for value in element
                ]
                for element in described.elements
            ],
        )

    return Content(
        segments=[view(segment) for segment in segments],
        component_separator=chars.component,
        element_separator=chars.element,
        terminator=chars.terminator,
    )
