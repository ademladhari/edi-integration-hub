"""The full syntax check of a file: envelope, message structure and segment contents."""

from collections.abc import Iterator

from edi_core.content import check_content
from edi_core.envelope import check_envelope
from edi_core.errors import ErrorCode, Issue
from edi_core.specs import Directory
from edi_core.structure import check_structure
from edi_core.tree import Interchange, Message, Segment

CONTROLLING_AGENCY = "UN"


def validate(interchange: Interchange, directory: Directory) -> tuple[Issue, ...]:
    """Every syntax problem in the file, in file order. Empty when it is valid."""
    # Without UNA both decimal marks are allowed. With UNA, only the one it names.
    marks = interchange.service_chars.decimal if interchange.has_una else ".,"

    issues = list(check_envelope(interchange))
    reported = {(issue.position.segment, issue.element, issue.component) for issue in issues}
    for segment in _service_segments(interchange):
        # The envelope check knows more about these places, so it has the last word on them.
        issues += [
            issue
            for issue in check_content(segment, directory.segments[segment.tag], {}, marks)
            if (issue.position.segment, issue.element, issue.component) not in reported
        ]
    for message in interchange.messages:
        issues += _check_message(message, directory, marks)
    return tuple(sorted(issues, key=lambda issue: issue.position.segment))


def _service_segments(interchange: Interchange) -> Iterator[Segment]:
    pairs = [(interchange.header, interchange.trailer)]
    pairs += [(group.header, group.trailer) for group in interchange.groups]
    pairs += [(message.header, message.trailer) for message in interchange.messages]
    for header, trailer in pairs:
        yield header
        if trailer:
            yield trailer


def _check_message(message: Message, directory: Directory, marks: str) -> Iterator[Issue]:
    header = message.header
    name, version, release, agency = (header.value(2, part) for part in range(1, 5))
    if not name.strip():
        return  # reported by the envelope check, and there is nothing to compare with
    supported = (directory.version, directory.release, CONTROLLING_AGENCY)
    if name not in directory.messages or (version, release, agency) != supported:
        yield Issue(
            ErrorCode.UNSUPPORTED_MESSAGE,
            f"message type {':'.join((name, version, release, agency))[:40]} is not supported",
            header.position,
            header.tag,
            element=2,
        )
        return
    yield from check_structure(message, directory.messages[name])
    for segment in message.body:
        if spec := directory.segments.get(segment.tag):
            yield from check_content(segment, spec, directory.codes, marks)
