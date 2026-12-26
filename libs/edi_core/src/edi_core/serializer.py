"""Writes a tree back to EDIFACT.

Counts and references in the trailers are worked out from the content, so a tree can't be
written with a wrong count. Empty values at the end of an element or segment are left out, as
the syntax rules ask (sections 6.4 and 7).
"""

import re

from edi_core.charsets import PYTHON_CODECS
from edi_core.tree import (
    Element,
    FunctionalGroup,
    Interchange,
    Message,
    Segment,
    ServiceChars,
)

DEFAULT_CHARS = ServiceChars()
TAG = re.compile(r"[A-Z][A-Z0-9]{2}")


class SerializeError(ValueError):
    """The tree holds something that EDIFACT, or its character set, can't express."""


def serialize(interchange: Interchange, line_breaks: bool = False) -> bytes:
    """The interchange as the bytes of a file, with one segment per line if asked."""
    chars = interchange.service_chars
    parts = []
    if interchange.has_una or chars != DEFAULT_CHARS:
        release = chars.release or " "
        parts.append(
            f"UNA{chars.component}{chars.element}{chars.decimal}{release}{chars.reserved}"
            f"{chars.terminator}"
        )
    parts += [write_segment(segment, chars) for segment in _segments(interchange)]
    text = "".join(part + ("\n" if line_breaks else "") for part in parts)
    try:
        return text.encode(PYTHON_CODECS[interchange.charset])
    except UnicodeEncodeError as error:
        raise SerializeError(
            f"{text[error.start]!r} can't be written in character set {interchange.charset}"
        ) from error


def _segments(interchange: Interchange) -> list[Segment]:
    segments = [interchange.header]
    for item in interchange.content:
        segments += _group(item) if isinstance(item, FunctionalGroup) else _message(item)
    count = len(interchange.groups) or len(interchange.messages)
    segments.append(Segment.build("UNZ", str(count), interchange.header.value(5)))
    return segments


def _group(group: FunctionalGroup) -> list[Segment]:
    segments = [group.header]
    for message in group.messages:
        segments += _message(message)
    segments.append(Segment.build("UNE", str(len(group.messages)), group.header.value(5)))
    return segments


def _message(message: Message) -> list[Segment]:
    count = len(message.body) + 2  # UNH and UNT count as well
    trailer = Segment.build("UNT", str(count), message.header.value(1))
    return [message.header, *message.body, trailer]


def write_segment(segment: Segment, chars: ServiceChars) -> str:
    """One segment as text, with its terminator."""
    if not TAG.fullmatch(segment.tag):
        raise SerializeError(f"{segment.tag!r} is not a segment tag")
    elements = _trim([_write_element(element, chars) for element in segment.elements])
    return chars.element.join([segment.tag, *elements]) + chars.terminator


def _write_element(element: Element, chars: ServiceChars) -> str:
    return chars.component.join(_trim([escape(value, chars) for value in element.components]))


def _trim(values: list[str]) -> list[str]:
    """Drop empty values at the end."""
    end = len(values)
    while end and not values[end - 1]:
        end -= 1
    return values[:end]


def escape(value: str, chars: ServiceChars) -> str:
    """A value as it is written in a file, with an escape character where it needs one."""
    special = {chars.component, chars.element, chars.terminator, chars.release}
    if special.isdisjoint(value):
        return value
    if chars.release is None:
        raise SerializeError(f"{value[:20]!r} holds a separator, and UNA switches escaping off")
    return "".join(chars.release + char if char in special else char for char in value)
