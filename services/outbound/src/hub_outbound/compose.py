"""Makes the file for a partner out of the ERP's answer. Nothing here touches the database."""

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from edi_core import (
    Directory,
    Interchange,
    Issue,
    Message,
    RuleSettings,
    Segment,
    ServiceChars,
    Severity,
    check_business_rules,
    parse,
    reply_header,
    serialize,
    validate,
)
from edi_mapping import OrderResponse, OutboundMapping

MESSAGE_REFERENCE = "1"  # every file holds one message


class InvalidOutput(ValueError):
    """The result breaks the rules, so it must not be sent."""

    def __init__(self, issues: tuple[Issue, ...]) -> None:
        super().__init__(f"the result is not valid, so it was not sent: {issues[0]}")
        self.issues = issues


@dataclass(frozen=True, slots=True)
class Composed:
    content: bytes
    warnings: tuple[Issue, ...]


def compose(
    document: dict[str, Any] | None,
    order_header: Segment,
    mapping: OutboundMapping,
    directory: Directory,
    rules: RuleSettings,
    reference: str,
    now: datetime,
) -> Composed:
    """The whole file. The addresses and the character set come from the header of their order.

    Raises MappingError if the template needs a value that isn't there, and ValueError for a
    broken document, a character they can't read, or an invalid result.
    """
    body = mapping.apply(OrderResponse.model_validate(document))
    charset = order_header.value(1)
    kind = (mapping.message_type, "D", "96A", "UN")
    message = Message(
        Segment.build("UNH", MESSAGE_REFERENCE, kind),
        body,
        Segment.build("UNT", str(len(body) + 2), MESSAGE_REFERENCE),
    )
    content = serialize(
        Interchange(
            service_chars=ServiceChars(),
            has_una=False,
            charset=charset,
            header=reply_header(order_header, charset, reference, now),
            content=(message,),
            trailer=Segment.build("UNZ", "1", reference),
        )
    )
    # Check the bytes that would be sent, with the same rules that partners have to follow.
    made = parse(content)
    issues = validate(made, directory) or check_business_rules(
        made, directory, rules, now.date(), {}
    )
    if errors := tuple(issue for issue in issues if issue.severity is Severity.ERROR):
        raise InvalidOutput(errors)
    return Composed(content, issues)
