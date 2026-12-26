"""Decides what to do with a received file: which messages are accepted, and what to answer.

Nothing here touches the database or the network, so every decision can be tested on its own.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from edi_core import (
    AcknowledgementError,
    Directory,
    EdifactSyntaxError,
    Interchange,
    Issue,
    Message,
    RuleSettings,
    Segment,
    Severity,
    acknowledge,
    arrange,
    check_business_rules,
    parse,
    read_despatched_quantities,
    read_header,
    reasons_to_reject,
    serialize,
    validate,
)
from edi_mapping import Selector

DOCUMENT_NUMBER = Selector.read("BGM 2")
ORDER_REFERENCE = Selector.read("RFF[ON] 1.2")
REFERENCE_FORMAT = "H{:08d}"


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


@dataclass(frozen=True, slots=True)
class ReadFile:
    """A file after parsing. `interchange` is None if that failed."""

    interchange: Interchange | None
    header: Segment | None
    """What is known of UNB, to answer a file that can't be read."""
    syntax_issues: tuple[Issue, ...]


def despatched_orders(file: ReadFile, directory: Directory) -> set[str]:
    """The orders that the despatch advices of this file refer to."""
    messages = file.interchange.messages if file.interchange else ()
    return {
        order
        for message in messages
        if message.header.value(2) == "DESADV"
        for order in read_despatched_quantities(message, directory)
    }


def read_file(data: bytes, directory: Directory) -> ReadFile:
    """Parse a file and check its syntax."""
    try:
        interchange = parse(data)
    except EdifactSyntaxError as error:
        return ReadFile(None, read_header(data), (error.issue,))
    return ReadFile(interchange, interchange.header, validate(interchange, directory))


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
    if not any(issue.severity is Severity.ERROR for issue in issues):
        # Business rules only make sense once the syntax is right.
        issues += check_business_rules(interchange, directory, settings, now.date(), ordered)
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
    return Finding(message, accepted, issues, message_type, reference, number, order)


@dataclass(frozen=True, slots=True)
class Answer:
    """The CONTRL file for the partner."""

    content: bytes
    accepted: bool


def answer(
    file: ReadFile, issues: tuple[Issue, ...], directory: Directory, reference: str, now: datetime
) -> Answer | str:
    """The answer to a file, or the reason why there is none."""
    subject = file.interchange or file.header
    if subject is None:
        return "the file has no readable UNB, so nobody can be answered"
    try:
        contrl = acknowledge(subject, issues, directory, reference, now)
    except AcknowledgementError as error:
        return str(error)
    if contrl is None:
        return "CONTRL is never answered with CONTRL"
    accepted = not any(issue.severity is Severity.ERROR for issue in issues)
    return Answer(serialize(contrl), accepted)


def issue_as_json(issue: Issue) -> dict[str, Any]:
    """What the dashboard needs to show the error and to find the place in the file."""
    return {
        "code": issue.code,
        "message": issue.message,
        "severity": issue.severity,
        "tag": issue.tag,
        "segment": issue.position.segment,
        "line": issue.position.line,
        "offset": issue.position.offset,
        "element": issue.element,
        "component": issue.component,
        "after": issue.after,
    }
