"""Structured errors: a stable code, a readable message and a place in the file."""

from dataclasses import dataclass
from enum import StrEnum


@dataclass(frozen=True, slots=True)
class Position:
    """Where a segment starts in the original file."""

    segment: int
    """Segment number in the file, counting from 1 at UNB. UNA is not a segment."""
    line: int
    """Line number, counting from 1."""
    offset: int
    """Bytes before the segment, counting from the first byte of the file."""


class SyntaxErrorCode(StrEnum):
    """Reasons a file can't be read as an interchange at all."""

    EMPTY_FILE = "EMPTY_FILE"
    INVALID_UNA = "INVALID_UNA"
    MISSING_UNB = "MISSING_UNB"
    UNSUPPORTED_CHARSET = "UNSUPPORTED_CHARSET"
    INVALID_CHARACTER = "INVALID_CHARACTER"
    UNTERMINATED_SEGMENT = "UNTERMINATED_SEGMENT"
    INVALID_TAG = "INVALID_TAG"
    MISPLACED_SEGMENT = "MISPLACED_SEGMENT"


class EdifactSyntaxError(ValueError):
    """The file can't be read. Carries a code and a position, not just text."""

    def __init__(self, code: SyntaxErrorCode, message: str, position: Position) -> None:
        super().__init__(
            f"{code}: {message} "
            f"(segment {position.segment}, line {position.line}, byte {position.offset})"
        )
        self.code = code
        self.message = message
        self.position = position
