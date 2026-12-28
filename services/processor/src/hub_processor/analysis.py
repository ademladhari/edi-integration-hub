"""Decides what to do with a received file: which messages are accepted, and what to answer.

Nothing here touches the database or the network, so every decision can be tested on its own.
"""

from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal

from edi_core import (
    AcknowledgementError,
    Directory,
    EdifactSyntaxError,
    ErrorCode,
    Interchange,
    Issue,
    Message,
    RuleSettings,
    Segment,
    Severity,
    Verdict,
    acknowledge,
    arrange,
    check_business_rules,
    parse,
    read_despatched_quantities,
    read_header,
    read_verdict,
    reasons_to_reject,
    serialize,
    sound_part,
    validate,
)
from edi_mapping import Selector

DOCUMENT_NUMBER = Selector.read("BGM 2")
ORDER_REFERENCE = Selector.read("RFF[ON] 1.2")


@dataclass(frozen=True, slots=True)
class Finding:
    """What we know about one message of a file."""

    message: Message | None
    """None if the file as a whole can't be read."""
    accepted: bool
    issues: tuple[Issue, ...]
    """For an accepted message, these are only warnings."""
    message_type: str = ""
    reference: str = ""
    document_number: str = ""
    order_number: str = ""
    despatched_orders: tuple[str, ...] = ()
    """For an accepted despatch advice, every order that it takes goods from."""


@dataclass(frozen=True, slots=True)
class ReadFile:
    """A file after parsing. `interchange` is None if that failed."""

    interchange: Interchange | None
    header: Segment | None
    """What is known of UNB, to answer a file that can't be read."""
    syntax_issues: tuple[Issue, ...]
    sound: Interchange | None = None
    """The messages with the right syntax. Only their contents can be trusted and checked."""


def despatched_orders(file: ReadFile, directory: Directory) -> set[str]:
    """The orders that the despatch advices of this file refer to."""
    messages = file.sound.messages if file.sound else ()
    return {order for message in messages for order in _orders_of(message, directory)}


def _orders_of(message: Message, directory: Directory) -> tuple[str, ...]:
    if message.header.value(2) != "DESADV":
        return ()
    return tuple(read_despatched_quantities(message, directory))


def read_file(data: bytes, directory: Directory) -> ReadFile:
    """Parse a file and check its syntax."""
    try:
        interchange = parse(data)
    except EdifactSyntaxError as error:
        return ReadFile(None, read_header(data), (error.issue,))
    issues = validate(interchange, directory)
    sound = sound_part(interchange, issues, directory)
    return ReadFile(interchange, interchange.header, issues, sound)


def first_message(file: ReadFile, directory: Directory) -> Finding | None:
    """What the first message says about itself, before anything is checked."""
    if file.interchange is None or not file.interchange.messages:
        return None
    return _describe(file.interchange.messages[0], False, (), directory)


def judge(
    file: ReadFile,
    directory: Directory,
    settings: RuleSettings,
    now: datetime,
    ordered: Mapping[str, Mapping[str, Decimal]],
) -> tuple[list[Finding], tuple[Issue, ...]]:
    """One finding per message, and all the issues of the file."""
    interchange, issues = file.interchange, file.syntax_issues
    if interchange is None:
        return [Finding(None, False, issues)], issues
    if file.sound:
        issues += check_business_rules(file.sound, directory, settings, now.date(), ordered)
    if not interchange.messages:
        return [Finding(None, False, issues)], issues
    reasons = reasons_to_reject(interchange, issues, directory)
    findings = []
    for message, errors in zip(interchange.messages, reasons, strict=True):
        warnings = tuple(
            issue
            for issue in issues
            if issue.severity is Severity.WARNING and _is_about(issue, message)
        )
        findings.append(_describe(message, not errors, errors + warnings, directory))
    return findings, issues


def verdict_of(finding: Finding, directory: Directory) -> Verdict | None:
    """What an accepted CONTRL says about a file of ours. None for every other message."""
    if finding.message is None or not finding.accepted or finding.message_type != "CONTRL":
        return None
    return read_verdict(finding.message, directory)


def refuse_unknown_reference(finding: Finding, verdict: Verdict) -> Finding:
    """A CONTRL about a file that we never sent."""
    assert finding.message is not None
    response = next(one for one in finding.message.body if one.tag == "UCI")
    text = f"we sent this partner no file with the reference {verdict.reference!r}"
    issue = Issue(ErrorCode.UNKNOWN_REFERENCE, text, response.position, "UCI", 1)
    return replace(finding, accepted=False, issues=(*finding.issues, issue))


def _is_about(issue: Issue, message: Message) -> bool:
    first = message.header.position.segment
    return first <= issue.position.segment < first + len(message.segments)


def _describe(
    message: Message, accepted: bool, issues: tuple[Issue, ...], directory: Directory
) -> Finding:
    """The numbers people search for. Read as far as possible, even from a broken message."""
    message_type = message.header.value(2).strip()
    number = order = ""
    if tree := arrange(message, directory):
        number = (DOCUMENT_NUMBER.find(tree) or (None, ""))[1]
        order = (ORDER_REFERENCE.find(tree) or (None, ""))[1]
        if message_type == "ORDERS":
            order = number
    reference = message.header.value(1).strip()
    despatched = _orders_of(message, directory) if accepted else ()
    return Finding(message, accepted, issues, message_type, reference, number, order, despatched)


@dataclass(frozen=True, slots=True)
class Answer:
    """The CONTRL file for the partner."""

    content: bytes
    accepted: bool


def answer(
    file: ReadFile, issues: tuple[Issue, ...], directory: Directory, reference: str, now: datetime
) -> Answer | str | None:
    """The answer to a file, or the reason why there is none. None for a CONTRL: it is an answer
    itself, so no answer is expected."""
    subject = file.interchange or file.header
    if subject is None:
        return "the file has no readable UNB, so nobody can be answered"
    try:
        contrl = acknowledge(subject, issues, directory, reference, now)
    except AcknowledgementError as error:
        return str(error)
    if contrl is None:
        return None
    accepted = not any(issue.severity is Severity.ERROR for issue in issues)
    return Answer(serialize(contrl), accepted)
