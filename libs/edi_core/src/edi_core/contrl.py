"""Builds the CONTRL message that tells a partner whether their file was accepted, and reads the
ones that partners send about ours.

CONTRL reports at the level where a problem lies: UCI answers for the interchange, UCF for a
functional group and UCM for a message. Below UCM, UCS points at a segment and UCD at a value.
What isn't mentioned is accepted.

Source: https://service.gefeg.com/jwg1/Archive/v3/mt/m01.htm (syntax version 3, sections 1.3
and 4.1), read on 2026-12-25. The structure itself is in specs/syntax3/CONTRL.yaml.
"""

from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from itertools import groupby

from edi_core.content import check_content
from edi_core.errors import ErrorCode, Issue, Severity
from edi_core.parser import parse
from edi_core.serializer import serialize
from edi_core.specs import Directory
from edi_core.tree import (
    FunctionalGroup,
    Interchange,
    Message,
    Segment,
    ServiceChars,
)
from edi_core.validator import validate

ACCEPTED = "7"  # 0083: this level acknowledged, the next one too if not explicitly rejected
REJECTED = "4"  # 0083: this level and all lower levels rejected
REFUSALS = ("3", "4", "6")  # 0083: every action that rejects something
SERVICE_TAGS = ("UNA", "UNB", "UNZ", "UNG", "UNE", "UNH", "UNT")
TEST_INDICATOR = 11  # element of UNB
MAX_SEGMENTS, MAX_VALUES = 999, 99  # how many UCS per message and UCD per segment fit


class AcknowledgementError(ValueError):
    """No valid CONTRL is possible, so the partner must be told in another way."""


def acknowledge(
    subject: Interchange | Segment,
    issues: Iterable[Issue],
    directory: Directory,
    reference: str,
    now: datetime,
) -> Interchange | None:
    """Answer an interchange. Warnings don't reject anything and are not reported.

    For a file that `parse` refused, pass its UNB segment (see `read_header`) and the issue.
    The reference identifies the answer itself, and must be new for every answer.

    Returns None if there is nothing to answer: CONTRL is never answered with CONTRL. Raises
    AcknowledgementError if the values that an answer must repeat are missing or invalid.
    """
    errors = [issue for issue in issues if issue.severity is Severity.ERROR]
    if isinstance(subject, Interchange):
        header, charset = subject.header, subject.charset
        messages = subject.messages
        if messages and all(message.header.value(2) == "CONTRL" for message in messages):
            return None
        body = _Report(subject, errors, directory).segments()
    else:
        header, charset = subject, subject.value(1)
        body = [_response("UCI", _interchange_id(header), errors[:1], True, directory)]

    answer = Interchange(
        service_chars=ServiceChars(),
        has_una=False,
        charset=charset,
        header=reply_header(header, charset, reference, now),
        content=(
            Message(
                Segment.build("UNH", "1", ("CONTRL", "D", "3", "UN")),
                tuple(body),
                Segment.build("UNT", str(len(body) + 2), "1"),
            ),
        ),
        trailer=Segment.build("UNZ", "1", reference),
    )
    # Check the bytes that would be sent, so that an invalid answer can never leave the hub.
    if problems := validate(parse(serialize(answer)), directory):
        # Prefer the problem in UCI: UNB repeats the same values with the partners swapped.
        problem = next((issue for issue in problems if issue.tag == "UCI"), problems[0])
        raise AcknowledgementError(f"no valid CONTRL is possible: {problem.message}")
    return answer


@dataclass(frozen=True, slots=True)
class Verdict:
    """What a partner's CONTRL says about a file that we sent."""

    reference: str
    """The control reference of our file."""
    accepted: bool
    reasons: tuple[str, ...]
    """The errors they name, in words."""


def read_verdict(message: Message, directory: Directory) -> Verdict:
    """Read a CONTRL message that `validate` accepts."""
    responses = [segment for segment in message.body if segment.tag in ("UCI", "UCF", "UCM")]
    interchange = responses[0]
    # The action follows the identity: reference, sender and recipient, or reference and type.
    actions = [segment.value(3 if segment.tag == "UCM" else 4) for segment in responses]
    names = directory.codes["0085"]
    reasons = []
    segment_number = ""
    for segment in message.body:
        if segment.tag == "UCS":
            segment_number, code, place = segment.value(1), segment.value(2), ""
        elif segment.tag == "UCD":
            code, place = segment.value(1), f", element {segment.value(2)}"
        else:
            code, place = segment.value(4 if segment.tag == "UCM" else 5), ""
            segment_number = ""
        if code:
            where = f" (segment {segment_number}{place})" if segment_number else ""
            reasons.append(f"{names.get(code, f'error {code}')}{where}")
    return Verdict(
        interchange.value(1), not any(action in REFUSALS for action in actions), tuple(reasons)
    )


def reasons_to_reject(
    subject: Interchange, issues: Iterable[Issue], directory: Directory
) -> list[tuple[Issue, ...]]:
    """The errors that reject each message, in file order. Empty for an accepted message.

    An error of the interchange or of a group rejects every message inside. This is what
    `acknowledge` tells the partner, so a message's status and the answer can't disagree.
    """
    report = _Report(subject, [i for i in issues if i.severity is Severity.ERROR], directory)
    report.segments()  # finds the errors that can only be reported one level up
    reasons = []
    for item in subject.content:
        group = item if isinstance(item, FunctionalGroup) else None
        above = list(report.top_level)
        if group:
            above += [e for e in report.errors if _is_at(e, group.header, group.trailer)]
        for message in group.messages if group else (item,):
            assert isinstance(message, Message)
            own = [e for e in report.errors if _is_in(e, message)]
            reasons.append(tuple(dict.fromkeys(above + own)))
    return reasons


def sound_part(
    interchange: Interchange, issues: Iterable[Issue], directory: Directory
) -> Interchange | None:
    """The file with only those messages that no error rejects. None if there are none.

    Business rules only make sense for a message whose syntax is right. But an error in one
    message must not keep the others from being checked.
    """
    reasons = reasons_to_reject(interchange, issues, directory)
    pairs = zip(interchange.messages, reasons, strict=True)
    sound = tuple(message for message, errors in pairs if not errors)
    return replace(interchange, content=sound) if sound else None


def reply_header(header: Segment, charset: str, reference: str, now: datetime) -> Segment:
    """UNB with sender and recipient swapped. An answer to a test is a test as well."""
    elements: list[str | tuple[str, ...]] = [
        (charset, "3"),
        (header.value(3, 1), header.value(3, 2)),
        (header.value(2, 1), header.value(2, 2), header.value(2, 3)),
        (now.strftime("%y%m%d"), now.strftime("%H%M")),
        reference,
    ]
    if indicator := header.value(TEST_INDICATOR):
        elements += [""] * (TEST_INDICATOR - 1 - len(elements)) + [indicator]
    return Segment.build("UNB", *elements)


class _Report:
    """Sorts the errors by level and writes one response per level."""

    def __init__(self, subject: Interchange, errors: list[Issue], directory: Directory) -> None:
        self.subject = subject
        self.errors = errors
        self.directory = directory
        self.top_level = [error for error in errors if not self._is_in_content(error)]

    def segments(self) -> list[Segment]:
        """UCI and everything below it."""
        below: list[Segment] = []
        # Groups and loose messages have different places in CONTRL. If a file mixes them, that
        # error rejects it as a whole.
        if not any(e.code is ErrorCode.GROUPS_AND_MESSAGES_MIXED for e in self.top_level):
            for item in self.subject.content:
                if isinstance(item, FunctionalGroup):
                    below += self._group(item)
                else:
                    below += self._message(item)
        rejected = bool(self.top_level)
        identity = _interchange_id(self.subject.header)
        return [
            _response("UCI", identity, self.top_level[:1], rejected, self.directory),
            *below,
        ]

    def _group(self, group: FunctionalGroup) -> list[Segment]:
        own = [e for e in self.errors if _is_at(e, group.header, group.trailer)]
        below = [segment for message in group.messages for segment in self._message(message)]
        if not own and not below:
            return []
        header = group.header
        identity = (header.value(5), _composite(header, 2), _composite(header, 3))
        response = _response("UCF", identity, own[:1], bool(own), self.directory)
        return [response, *below] if self._can_send(response, own) else []

    def _message(self, message: Message) -> list[Segment]:
        header = message.header
        if header.value(2) == "CONTRL":
            return []
        errors = [e for e in self.errors if _is_in(e, message)]
        if not errors:
            return []
        own = [e for e in errors if _is_at(e, header, message.trailer) and e.tag in SERVICE_TAGS]
        inside = [e for e in errors if e not in own]
        identity = (header.value(1), _composite(header, 2))
        response = _response("UCM", identity, own[:1], True, self.directory)
        if not self._can_send(response, own or inside):
            return []
        return [response, *_segment_errors(inside, header, self.directory)]

    def _can_send(self, response: Segment, errors: list[Issue]) -> bool:
        """A response must repeat the header's reference and type. If those are missing, there is
        no valid response at this level, so the whole interchange is rejected with that error."""
        spec = self.directory.segments[response.tag]
        if not list(check_content(response, spec, self.directory.codes, ".")):
            return True
        self.top_level += errors[:1]
        return False

    def _is_in_content(self, error: Issue) -> bool:
        for item in self.subject.content:
            if isinstance(item, FunctionalGroup) and _is_at(error, item.header, item.trailer):
                return True
        return any(_is_in(error, message) for message in self.subject.messages)


def _is_at(error: Issue, header: Segment, trailer: Segment | None) -> bool:
    places = {header.position.segment, trailer.position.segment if trailer else None}
    return error.position.segment in places


def _is_in(error: Issue, message: Message) -> bool:
    first = message.header.position.segment
    return first <= error.position.segment < first + len(message.segments)


def _interchange_id(header: Segment) -> tuple[str | tuple[str, ...], ...]:
    return (header.value(5), _composite(header, 2), _composite(header, 3))


def _composite(segment: Segment, element: int) -> tuple[str, ...]:
    return segment.elements[element - 1].components if element <= len(segment.elements) else ()


def _response(
    tag: str,
    identity: Sequence[str | tuple[str, ...]],
    errors: list[Issue],
    rejected: bool,
    directory: Directory,
) -> Segment:
    """UCI, UCF or UCM. Each has room for one error, about a header or trailer."""
    elements: list[str | tuple[str, ...]] = [*identity, REJECTED if rejected else ACCEPTED]
    for error in errors:
        elements.append(error.syntax_error)
        if error.tag in SERVICE_TAGS:
            elements.append(error.tag)
            if error.element:
                elements.append(_place(error, directory))
    return Segment.build(tag, *elements)


def _segment_errors(
    errors: list[Issue], header: Segment, directory: Directory
) -> Iterator[Segment]:
    """UCS and UCD for the errors inside a message, one UCS per segment."""
    first = header.position.segment

    def position(error: Issue) -> int:
        # UNH is segment 1. A gap is reported at the last segment before it.
        return (error.after or error.position.segment) - first + 1

    made = 0
    for number, found in groupby(sorted(errors, key=position), key=position):
        issues = list(found)
        values = [error for error in issues if error.element]
        whole = [error for error in issues if not error.element]
        # UCS holds one error about the segment itself, so each further one needs its own UCS.
        for index in range(max(len(whole), 1)):
            if made == MAX_SEGMENTS:
                return
            made += 1
            code = (whole[index].syntax_error,) if whole else ()
            yield Segment.build("UCS", str(number), *code)
            if index == 0:
                for error in values[:MAX_VALUES]:
                    yield Segment.build("UCD", error.syntax_error, _place(error, directory))


def _place(error: Issue, directory: Directory) -> tuple[str, ...]:
    """Element and component as CONTRL counts them: the segment tag is position 1."""
    assert error.element is not None
    place = str(error.element + 1)
    spec = directory.segments.get(error.tag or "")
    known = spec.elements[error.element - 1 : error.element] if spec else ()
    if error.component and any(element.composite for element in known):
        return (place, str(error.component))
    return (place,)
