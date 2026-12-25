"""Cuts the bytes of a file into raw segments, before any text decoding.

Working on bytes keeps offsets exact and lets one pass serve every character set: separators
are ASCII, and no supported encoding uses ASCII bytes inside a longer character.
"""

import re
from collections.abc import Iterator
from dataclasses import dataclass

from edi_core.errors import EdifactSyntaxError, ErrorCode, Issue, Position
from edi_core.tree import ServiceChars

UTF8_BOM = b"\xef\xbb\xbf"
UNA_LENGTH = 9  # "UNA" and six characters
BETWEEN_SEGMENTS = b" \t\r\n"
TAG = re.compile(rb"[A-Z][A-Z0-9]{2}")


@dataclass(frozen=True, slots=True)
class RawSegment:
    """A segment split into elements and components: unescaped, but still bytes."""

    tag: str
    elements: tuple[tuple[bytes, ...], ...]
    position: Position


def read_service_chars(data: bytes) -> tuple[ServiceChars, bool, int]:
    """Return the service characters, whether UNA was present, and where to read on from."""
    start = len(UTF8_BOM) if data.startswith(UTF8_BOM) else 0
    start = _skip_blanks(data, start)
    if not data.startswith(b"UNA", start):
        return ServiceChars(), False, start

    position = Position(segment=1, line=1 + _count_lines(data[:start]), offset=start)
    una = data[start : start + UNA_LENGTH]
    if len(una) < UNA_LENGTH or not una.isascii():
        raise EdifactSyntaxError(
            Issue(
                ErrorCode.INVALID_UNA,
                "UNA must be followed by six ASCII characters",
                position,
                "UNA",
            )
        )
    component, element, decimal, release, reserved, terminator = list(una[3:].decode("ascii"))
    separators = [component, element, terminator]
    if any(char == " " or char.isalnum() for char in [*separators, release.strip()]):
        raise EdifactSyntaxError(
            Issue(
                ErrorCode.INVALID_UNA,
                "a separator can't be a space, letter or digit",
                position,
                "UNA",
            )
        )
    in_use = [*separators, decimal, *([] if release == " " else [release])]
    if len(set(in_use)) < len(in_use):
        raise EdifactSyntaxError(
            Issue(ErrorCode.INVALID_UNA, "UNA uses the same character twice", position, "UNA")
        )
    chars = ServiceChars(
        component=component,
        element=element,
        decimal=decimal,
        release=None if release == " " else release,
        reserved=reserved,
        terminator=terminator,
    )
    return chars, True, start + UNA_LENGTH


def split_segments(data: bytes, chars: ServiceChars, start: int) -> Iterator[RawSegment]:
    """Yield each segment from the start offset on. Blanks between segments are skipped."""
    element, component = chars.element.encode(), chars.component.encode()
    release = chars.release.encode() if chars.release else None
    segment_end = _segment_pattern(chars.terminator.encode(), release)

    number, line, counted_to = 0, 1, 0
    offset = _skip_blanks(data, start)
    while offset < len(data):
        number += 1
        line += _count_lines(data[counted_to:offset])
        counted_to = offset
        position = Position(segment=number, line=line, offset=offset)

        match = segment_end.match(data, offset)
        if match is None:
            raise EdifactSyntaxError(
                Issue(
                    ErrorCode.UNTERMINATED_SEGMENT,
                    f"the file ends before the segment terminator {chars.terminator!r}",
                    position,
                )
            )
        tag, *elements = _split(match[1], element, release)
        if not TAG.fullmatch(tag):
            raise EdifactSyntaxError(
                Issue(
                    ErrorCode.INVALID_TAG,
                    f"{tag[:20]!r} is not a segment tag (three capital letters or digits)",
                    position,
                )
            )
        yield RawSegment(
            tag=tag.decode("ascii"),
            elements=tuple(
                tuple(_unescape(part, release) for part in _split(raw, component, release))
                for raw in elements
            ),
            position=position,
        )
        offset = _skip_blanks(data, match.end())


def _segment_pattern(terminator: bytes, release: bytes | None) -> re.Pattern[bytes]:
    """Match up to the first terminator that isn't escaped.

    The possessive quantifiers (++ and *+) never backtrack, so a hostile file can't make
    the search slow.
    """
    end = re.escape(terminator)
    if release is None:
        return re.compile(rb"([^%b]*+)%b" % (end, end))
    esc = re.escape(release)
    return re.compile(rb"((?:[^%b%b]++|%b.)*+)%b" % (end, esc, esc, end), re.DOTALL)


def _split(raw: bytes, separator: bytes, release: bytes | None) -> list[bytes]:
    """Split at separators that aren't escaped. Escapes stay in the parts."""
    if release is None or release not in raw:
        return raw.split(separator)
    parts = []
    start = index = 0
    while index < len(raw):
        char = raw[index : index + 1]
        if char == release:
            index += 2  # skip the escaped character as well
            continue
        if char == separator:
            parts.append(raw[start:index])
            start = index + 1
        index += 1
    parts.append(raw[start:])
    return parts


def _unescape(raw: bytes, release: bytes | None) -> bytes:
    if release is None or release not in raw:
        return raw
    return re.sub(re.escape(release) + rb"(.)", rb"\1", raw, flags=re.DOTALL)


def _skip_blanks(data: bytes, offset: int) -> int:
    while offset < len(data) and data[offset] in BETWEEN_SEGMENTS:
        offset += 1
    return offset


def _count_lines(data: bytes) -> int:
    """Line breaks in the data, with CRLF counted once."""
    return data.count(b"\n") + data.count(b"\r") - data.count(b"\r\n")
