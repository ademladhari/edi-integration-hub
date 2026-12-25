"""Checks the wrappers around the data: do headers and trailers exist, and do they agree?

Three levels nest in each other: the interchange (UNB/UNZ), optional functional groups
(UNG/UNE) and messages (UNH/UNT). A trailer repeats its header's reference and counts what
lies between them, which is how a receiver notices that part of a file was lost.

Source: the EDIFACT syntax version 3 service segment directory, read on 2026-12-25:
https://service.gefeg.com/jwg1/Archive/v3/se/sl1.htm
"""

import re
from collections.abc import Iterator
from types import MappingProxyType

from edi_core.errors import ErrorCode, Issue
from edi_core.tree import FunctionalGroup, Interchange, Message, Segment

SUPPORTED_SYNTAX_VERSIONS = ("1", "2", "3")
COUNT = re.compile(r"[0-9]{1,6}")  # format n..6

# Mandatory values per header: element, component, data element number and name.
MANDATORY = MappingProxyType(
    {
        "UNB": (
            (1, 1, "0001 syntax identifier"),
            (1, 2, "0002 syntax version number"),
            (2, 1, "0004 sender identification"),
            (3, 1, "0010 recipient identification"),
            (4, 1, "0017 date of preparation"),
            (4, 2, "0019 time of preparation"),
            (5, 1, "0020 interchange control reference"),
        ),
        "UNG": (
            (1, 1, "0038 functional group identification"),
            (2, 1, "0040 sender identification"),
            (3, 1, "0044 recipient identification"),
            (4, 1, "0017 date of preparation"),
            (4, 2, "0019 time of preparation"),
            (5, 1, "0048 functional group reference number"),
            (6, 1, "0051 controlling agency"),
            (7, 1, "0052 message version number"),
            (7, 2, "0054 message release number"),
        ),
        "UNH": (
            (1, 1, "0062 message reference number"),
            (2, 1, "0065 message type"),
            (2, 2, "0052 message version number"),
            (2, 3, "0054 message release number"),
            (2, 4, "0051 controlling agency"),
        ),
        "UNT": (
            (1, 1, "0074 number of segments in the message"),
            (2, 1, "0062 message reference number"),
        ),
        "UNE": (
            (1, 1, "0060 number of messages"),
            (2, 1, "0048 functional group reference number"),
        ),
        "UNZ": (
            (1, 1, "0036 interchange control count"),
            (2, 1, "0020 interchange control reference"),
        ),
    }
)

# Which element of each header holds the reference that its trailer repeats.
REFERENCE_ELEMENT = MappingProxyType({"UNB": 5, "UNG": 5, "UNH": 1})


def check_envelope(interchange: Interchange) -> tuple[Issue, ...]:
    """Every problem in the headers and trailers. Empty when the envelope is sound."""
    return tuple(_check_interchange(interchange))


def _check_interchange(interchange: Interchange) -> Iterator[Issue]:
    header = interchange.header
    yield from _check_mandatory(header)
    version = header.value(1, 2)
    if version and version not in SUPPORTED_SYNTAX_VERSIONS:
        yield _issue(
            ErrorCode.UNSUPPORTED_SYNTAX_VERSION,
            f"syntax version {version[:20]!r} is not supported, only 1 to 3",
            header,
            element=1,
            component=2,
        )
    if not interchange.messages:
        yield _issue(ErrorCode.NO_MESSAGES, "the interchange holds no messages", header)

    seen: set[str] = set()
    for item in interchange.content:
        if isinstance(item, FunctionalGroup):
            yield from _check_group(item, seen)
        else:
            yield from _check_message(item, seen)

    # UNZ counts the groups when there are any, and the messages otherwise.
    groups = len(interchange.groups)
    if groups and groups < len(interchange.content):
        yield _issue(
            ErrorCode.GROUPS_AND_MESSAGES_MIXED,
            "some messages are in functional groups and others are not",
            header,
        )
        actual = None  # it isn't clear what UNZ should count
    else:
        actual = groups or len(interchange.messages)
    counted = "functional groups" if groups else "messages"
    yield from _check_trailer(header, interchange.trailer, "UNZ", actual, counted)


def _check_group(group: FunctionalGroup, seen: set[str]) -> Iterator[Issue]:
    yield from _check_mandatory(group.header)
    if not group.messages:
        yield _issue(ErrorCode.NO_MESSAGES, "the functional group holds no messages", group.header)
    for message in group.messages:
        yield from _check_message(message, seen)
    yield from _check_trailer(group.header, group.trailer, "UNE", len(group.messages), "messages")


def _check_message(message: Message, seen: set[str]) -> Iterator[Issue]:
    header = message.header
    yield from _check_mandatory(header)
    reference = header.value(1).strip()
    if reference in seen:
        yield _issue(
            ErrorCode.DUPLICATE_REFERENCE,
            f"message reference {reference[:20]!r} is used more than once",
            header,
            element=1,
            component=1,
        )
    elif reference:
        seen.add(reference)
    segments = len(message.segments)
    yield from _check_trailer(header, message.trailer, "UNT", segments, "segments")


def _check_mandatory(segment: Segment) -> Iterator[Issue]:
    for element, component, name in MANDATORY[segment.tag]:
        if not segment.value(element, component).strip():
            yield _issue(
                ErrorCode.MISSING_ELEMENT,
                f"{segment.tag} has no value for {name}",
                segment,
                element,
                component,
            )


def _check_trailer(
    header: Segment, trailer: Segment | None, trailer_tag: str, actual: int | None, counted: str
) -> Iterator[Issue]:
    """Check a trailer against its header and its contents. Skip the count if actual is None."""
    if trailer is None:
        yield Issue(
            ErrorCode.MISSING_TRAILER,
            f"{header.tag} is never closed by {trailer_tag}",
            header.position,
            trailer_tag,
        )
        return
    yield from _check_mandatory(trailer)

    count = trailer.value(1)
    if count.strip() and not COUNT.fullmatch(count):
        yield _issue(
            ErrorCode.INVALID_COUNT,
            f"{trailer_tag} gives {count[:20]!r} as a count, not a number of up to six digits",
            trailer,
            element=1,
            component=1,
        )
    elif count.strip() and actual is not None and int(count) != actual:
        yield _issue(
            ErrorCode.COUNT_MISMATCH,
            f"{trailer_tag} counts {int(count)} {counted}, but there are {actual}",
            trailer,
            element=1,
            component=1,
        )

    sent, repeated = header.value(REFERENCE_ELEMENT[header.tag]), trailer.value(2)
    if sent.strip() and repeated.strip() and sent != repeated:
        yield _issue(
            ErrorCode.REFERENCE_MISMATCH,
            f"{trailer_tag} repeats reference {repeated[:20]!r}, "
            f"but {header.tag} has {sent[:20]!r}",
            trailer,
            element=2,
            component=1,
        )


def _issue(
    code: ErrorCode,
    message: str,
    segment: Segment,
    element: int | None = None,
    component: int | None = None,
) -> Issue:
    return Issue(code, message, segment.position, segment.tag, element, component)
