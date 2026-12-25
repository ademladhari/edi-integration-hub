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

    # The file can't be read, so there is no tree (raised by parse).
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


class SyntaxErrorCode(StrEnum):
    """The codes a CONTRL acknowledgement uses (data element 0085), as far as we need them.

    Source: UN/EDIFACT service code list 40003, element 0085, read on 2026-12-25:
    https://www.stylusstudio.com/edifact/40003/0085.htm
    Codes that list marks for removal are not used.
    """

    VERSION_OR_LEVEL_NOT_SUPPORTED = "2"
    INVALID_VALUE = "12"
    MISSING = "13"
    INVALID_SERVICE_CHARACTER = "20"
    INVALID_CHARACTERS = "21"
    DUPLICATE_DETECTED = "26"
    REFERENCES_DO_NOT_MATCH = "28"
    COUNT_DOES_NOT_MATCH = "29"
    GROUPS_AND_MESSAGES_MIXED = "30"
    LOWER_LEVEL_EMPTY = "32"
    OUTSIDE_MESSAGE_OR_GROUP = "33"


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
