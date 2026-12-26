"""Structured errors: a stable code, a readable message and a place in the file."""

from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType


@dataclass(frozen=True, slots=True)
class Position:
    """Where a segment starts in the original file."""

    segment: int
    """Segment number in the file, counting from 1 at UNB. UNA is not a segment."""
    line: int
    """Line number, counting from 1."""
    offset: int
    """Bytes before the segment, counting from the first byte of the file."""


class ErrorCode(StrEnum):
    """Every problem the library reports."""

    # The file can't be read, so there is no tree (raised by parse). A zero byte inside a value is
    # also an INVALID_CHARACTER, but the file stays readable (listed by validate).
    EMPTY_FILE = "EMPTY_FILE"
    INVALID_UNA = "INVALID_UNA"
    MISSING_UNB = "MISSING_UNB"
    UNSUPPORTED_CHARSET = "UNSUPPORTED_CHARSET"
    INVALID_CHARACTER = "INVALID_CHARACTER"
    UNTERMINATED_SEGMENT = "UNTERMINATED_SEGMENT"
    INVALID_TAG = "INVALID_TAG"
    MISPLACED_SEGMENT = "MISPLACED_SEGMENT"

    # The headers and trailers are wrong (listed by check_envelope).
    UNSUPPORTED_SYNTAX_VERSION = "UNSUPPORTED_SYNTAX_VERSION"
    MISSING_ELEMENT = "MISSING_ELEMENT"
    MISSING_TRAILER = "MISSING_TRAILER"
    INVALID_COUNT = "INVALID_COUNT"
    COUNT_MISMATCH = "COUNT_MISMATCH"
    REFERENCE_MISMATCH = "REFERENCE_MISMATCH"
    DUPLICATE_REFERENCE = "DUPLICATE_REFERENCE"
    GROUPS_AND_MESSAGES_MIXED = "GROUPS_AND_MESSAGES_MIXED"
    NO_MESSAGES = "NO_MESSAGES"

    # A message breaks the rules of its type (listed by validate).
    UNSUPPORTED_MESSAGE = "UNSUPPORTED_MESSAGE"
    MISSING_SEGMENT = "MISSING_SEGMENT"
    UNKNOWN_SEGMENT = "UNKNOWN_SEGMENT"
    WRONG_ORDER = "WRONG_ORDER"
    TOO_MANY_SEGMENTS = "TOO_MANY_SEGMENTS"
    TOO_MANY_GROUPS = "TOO_MANY_GROUPS"
    TOO_MANY_VALUES = "TOO_MANY_VALUES"
    INVALID_TYPE = "INVALID_TYPE"
    TOO_LONG = "TOO_LONG"
    TOO_SHORT = "TOO_SHORT"
    UNKNOWN_CODE = "UNKNOWN_CODE"

    # The message is well formed, but doesn't make sense (listed by check_business_rules).
    WRONG_LINE_AMOUNT = "WRONG_LINE_AMOUNT"
    WRONG_LINE_TOTAL = "WRONG_LINE_TOTAL"
    WRONG_TAX_AMOUNT = "WRONG_TAX_AMOUNT"
    WRONG_INVOICE_TOTAL = "WRONG_INVOICE_TOTAL"
    INVALID_DATE = "INVALID_DATE"
    INVALID_GTIN = "INVALID_GTIN"
    INVALID_GLN = "INVALID_GLN"
    DUPLICATE_LINE_NUMBER = "DUPLICATE_LINE_NUMBER"
    DESPATCHED_TOO_MUCH = "DESPATCHED_TOO_MUCH"

    # A CONTRL answers something that was never sent (found by whoever knows what was sent).
    UNKNOWN_REFERENCE = "UNKNOWN_REFERENCE"


class Severity(StrEnum):
    """Whether an issue rejects the message or is only worth knowing."""

    ERROR = "error"
    WARNING = "warning"


class SyntaxErrorCode(StrEnum):
    """The codes a CONTRL acknowledgement uses (data element 0085), as far as we need them.

    Source: element 0085 in the D.96A service code list, which is in specs/d96a/codes.yaml.
    Codes that later versions of the list removed (1 and 3 to 11) are not used:
    https://www.stylusstudio.com/edifact/40003/0085.htm
    """

    VERSION_OR_LEVEL_NOT_SUPPORTED = "2"
    INVALID_VALUE = "12"
    MISSING = "13"
    NOT_SUPPORTED_IN_THIS_POSITION = "15"
    TOO_MANY_CONSTITUENTS = "16"
    NO_AGREEMENT = "17"
    INVALID_SERVICE_CHARACTER = "20"
    INVALID_CHARACTERS = "21"
    DUPLICATE_DETECTED = "26"
    REFERENCES_DO_NOT_MATCH = "28"
    COUNT_DOES_NOT_MATCH = "29"
    GROUPS_AND_MESSAGES_MIXED = "30"
    LOWER_LEVEL_EMPTY = "32"
    OUTSIDE_MESSAGE_OR_GROUP = "33"
    TOO_MANY_SEGMENT_REPETITIONS = "35"
    TOO_MANY_GROUP_REPETITIONS = "36"
    INVALID_TYPE_OF_CHARACTERS = "37"
    ELEMENT_TOO_LONG = "39"
    ELEMENT_TOO_SHORT = "40"


CONTRL_CODES = MappingProxyType(
    {
        ErrorCode.EMPTY_FILE: SyntaxErrorCode.MISSING,
        ErrorCode.INVALID_UNA: SyntaxErrorCode.INVALID_SERVICE_CHARACTER,
        ErrorCode.MISSING_UNB: SyntaxErrorCode.MISSING,
        ErrorCode.UNSUPPORTED_CHARSET: SyntaxErrorCode.VERSION_OR_LEVEL_NOT_SUPPORTED,
        ErrorCode.INVALID_CHARACTER: SyntaxErrorCode.INVALID_CHARACTERS,
        ErrorCode.UNTERMINATED_SEGMENT: SyntaxErrorCode.MISSING,
        ErrorCode.INVALID_TAG: SyntaxErrorCode.INVALID_VALUE,
        ErrorCode.MISPLACED_SEGMENT: SyntaxErrorCode.OUTSIDE_MESSAGE_OR_GROUP,
        ErrorCode.UNSUPPORTED_SYNTAX_VERSION: SyntaxErrorCode.VERSION_OR_LEVEL_NOT_SUPPORTED,
        ErrorCode.MISSING_ELEMENT: SyntaxErrorCode.MISSING,
        ErrorCode.MISSING_TRAILER: SyntaxErrorCode.MISSING,
        ErrorCode.INVALID_COUNT: SyntaxErrorCode.INVALID_VALUE,
        ErrorCode.COUNT_MISMATCH: SyntaxErrorCode.COUNT_DOES_NOT_MATCH,
        ErrorCode.REFERENCE_MISMATCH: SyntaxErrorCode.REFERENCES_DO_NOT_MATCH,
        ErrorCode.DUPLICATE_REFERENCE: SyntaxErrorCode.DUPLICATE_DETECTED,
        ErrorCode.GROUPS_AND_MESSAGES_MIXED: SyntaxErrorCode.GROUPS_AND_MESSAGES_MIXED,
        ErrorCode.NO_MESSAGES: SyntaxErrorCode.LOWER_LEVEL_EMPTY,
        ErrorCode.UNSUPPORTED_MESSAGE: SyntaxErrorCode.NO_AGREEMENT,
        ErrorCode.MISSING_SEGMENT: SyntaxErrorCode.MISSING,
        ErrorCode.UNKNOWN_SEGMENT: SyntaxErrorCode.NOT_SUPPORTED_IN_THIS_POSITION,
        ErrorCode.WRONG_ORDER: SyntaxErrorCode.NOT_SUPPORTED_IN_THIS_POSITION,
        ErrorCode.TOO_MANY_SEGMENTS: SyntaxErrorCode.TOO_MANY_SEGMENT_REPETITIONS,
        ErrorCode.TOO_MANY_GROUPS: SyntaxErrorCode.TOO_MANY_GROUP_REPETITIONS,
        ErrorCode.TOO_MANY_VALUES: SyntaxErrorCode.TOO_MANY_CONSTITUENTS,
        ErrorCode.INVALID_TYPE: SyntaxErrorCode.INVALID_TYPE_OF_CHARACTERS,
        ErrorCode.TOO_LONG: SyntaxErrorCode.ELEMENT_TOO_LONG,
        ErrorCode.TOO_SHORT: SyntaxErrorCode.ELEMENT_TOO_SHORT,
        ErrorCode.UNKNOWN_CODE: SyntaxErrorCode.INVALID_VALUE,
        ErrorCode.WRONG_LINE_AMOUNT: SyntaxErrorCode.INVALID_VALUE,
        ErrorCode.WRONG_LINE_TOTAL: SyntaxErrorCode.INVALID_VALUE,
        ErrorCode.WRONG_TAX_AMOUNT: SyntaxErrorCode.INVALID_VALUE,
        ErrorCode.WRONG_INVOICE_TOTAL: SyntaxErrorCode.INVALID_VALUE,
        ErrorCode.INVALID_DATE: SyntaxErrorCode.INVALID_VALUE,
        ErrorCode.INVALID_GTIN: SyntaxErrorCode.INVALID_VALUE,
        ErrorCode.INVALID_GLN: SyntaxErrorCode.INVALID_VALUE,
        ErrorCode.DUPLICATE_LINE_NUMBER: SyntaxErrorCode.DUPLICATE_DETECTED,
        ErrorCode.DESPATCHED_TOO_MUCH: SyntaxErrorCode.INVALID_VALUE,
        ErrorCode.UNKNOWN_REFERENCE: SyntaxErrorCode.REFERENCES_DO_NOT_MATCH,
    }
)


@dataclass(frozen=True, slots=True)
class Issue:
    """One problem in a file."""

    code: ErrorCode
    message: str
    position: Position
    """The segment to look at. For a missing trailer, the header it belongs to."""
    tag: str | None = None
    """The segment the problem is about. For a missing trailer, the trailer's tag."""
    element: int | None = None
    """Element in the segment, counting from 1 after the tag. CONTRL counts the tag as 1."""
    component: int | None = None
    """Component in the element, counting from 1."""
    severity: Severity = Severity.ERROR
    after: int | None = None
    """For a missing segment, the number of the last segment before the gap."""

    @property
    def syntax_error(self) -> SyntaxErrorCode:
        """The matching code for a CONTRL acknowledgement."""
        return CONTRL_CODES[self.code]

    def __str__(self) -> str:
        place = self.position
        return (
            f"{self.code}: {self.message} "
            f"(segment {place.segment}, line {place.line}, byte {place.offset})"
        )


class EdifactSyntaxError(ValueError):
    """The file can't be read at all. The issue says why and where."""

    def __init__(self, issue: Issue) -> None:
        super().__init__(str(issue))
        self.issue = issue
