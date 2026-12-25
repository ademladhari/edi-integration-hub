"""Turns the bytes of an EDIFACT file into a typed tree."""

from edi_core.charsets import PYTHON_CODECS
from edi_core.errors import EdifactSyntaxError, ErrorCode, Issue, Position
from edi_core.tokenizer import RawSegment, read_service_chars, split_segments
from edi_core.tree import Element, FunctionalGroup, Interchange, Message, Segment


def parse(data: bytes) -> Interchange:
    """Read one interchange.

    Raises EdifactSyntaxError when the file can't be read at all. Missing trailers and wrong
    counts are left in the tree for the envelope checks, which can report several at once.
    """
    chars, has_una, start = read_service_chars(data)
    raw_segments = split_segments(data, chars, start)

    first = next(raw_segments, None)
    if first is None:
        raise EdifactSyntaxError(
            Issue(ErrorCode.EMPTY_FILE, "the file holds no segments", Position(1, 1, start))
        )
    charset = _read_charset(first)
    codec = PYTHON_CODECS[charset]

    builder = _TreeBuilder()
    header = _decode(first, codec)
    for raw in raw_segments:
        builder.add(_decode(raw, codec))
    builder.close_group()
    return Interchange(
        service_chars=chars,
        has_una=has_una,
        charset=charset,
        header=header,
        content=tuple(builder.content),
        trailer=builder.trailer,
    )


def read_header(data: bytes) -> Segment | None:
    """The UNB segment alone, for answering a file that `parse` refuses. None if unreadable."""
    try:
        chars, _, start = read_service_chars(data)
        first = next(split_segments(data, chars, start), None)
        return _decode(first, PYTHON_CODECS[_read_charset(first)]) if first else None
    except EdifactSyntaxError:
        return None


def _read_charset(first: RawSegment) -> str:
    if first.tag != "UNB":
        raise EdifactSyntaxError(
            Issue(
                ErrorCode.MISSING_UNB,
                f"the first segment must be UNB, not {first.tag}",
                first.position,
                "UNB",
            )
        )
    identifier = first.elements[0][0].decode("ascii", "replace") if first.elements else ""
    if identifier not in PYTHON_CODECS:
        raise EdifactSyntaxError(
            Issue(
                ErrorCode.UNSUPPORTED_CHARSET,
                f"UNB names the character set {identifier[:20]!r}, which is not supported",
                first.position,
                "UNB",
                element=1,
                component=1,
            )
        )
    return identifier


def _decode(raw: RawSegment, codec: str) -> Segment:
    elements = []
    for element_number, components in enumerate(raw.elements, start=1):
        try:
            elements.append(Element(tuple(part.decode(codec) for part in components)))
        except UnicodeDecodeError as error:
            byte = error.object[error.start]
            raise EdifactSyntaxError(
                Issue(
                    ErrorCode.INVALID_CHARACTER,
                    f"{raw.tag} element {element_number} holds byte 0x{byte:02X}, "
                    f"which is not valid {codec} text",
                    raw.position,
                    raw.tag,
                    element_number,
                )
            ) from error
    return Segment(raw.tag, tuple(elements), raw.position)


class _TreeBuilder:
    """Sorts segments into messages and groups as they arrive."""

    def __init__(self) -> None:
        self.content: list[FunctionalGroup | Message] = []
        self.trailer: Segment | None = None
        self._group_header: Segment | None = None
        self._group_messages: list[Message] = []
        self._message_header: Segment | None = None
        self._message_body: list[Segment] = []

    def add(self, segment: Segment) -> None:
        if self.trailer:
            raise _misplaced(segment, "comes after UNZ, the end of the interchange")
        match segment.tag:
            case "UNB":
                raise _misplaced(segment, "starts a second interchange, but a file holds only one")
            case "UNG":
                self.close_group()
                self._group_header = segment
            case "UNE":
                if self._group_header is None:
                    raise _misplaced(segment, "ends a group that UNG never started")
                self.close_group(segment)
            case "UNH":
                self._close_message()
                self._message_header = segment
            case "UNT":
                if self._message_header is None:
                    raise _misplaced(segment, "ends a message that UNH never started")
                self._close_message(segment)
            case "UNZ":
                self.close_group()
                self.trailer = segment
            case _:
                if self._message_header is None:
                    raise _misplaced(segment, "is outside any message")
                self._message_body.append(segment)

    def close_group(self, trailer: Segment | None = None) -> None:
        """Close what is open: the message first, then the group around it."""
        self._close_message()
        if self._group_header:
            self.content.append(
                FunctionalGroup(self._group_header, tuple(self._group_messages), trailer)
            )
            self._group_header = None
            self._group_messages = []

    def _close_message(self, trailer: Segment | None = None) -> None:
        if self._message_header:
            message = Message(self._message_header, tuple(self._message_body), trailer)
            (self._group_messages if self._group_header else self.content).append(message)
            self._message_header = None
            self._message_body = []


def _misplaced(segment: Segment, reason: str) -> EdifactSyntaxError:
    return EdifactSyntaxError(
        Issue(ErrorCode.MISPLACED_SEGMENT, f"{segment.tag} {reason}", segment.position, segment.tag)
    )
