"""The parsed file as immutable objects: interchange, groups, messages, segments, elements."""

from collections.abc import Iterator
from dataclasses import dataclass, field

from edi_core.errors import Position


@dataclass(frozen=True, slots=True)
class ServiceChars:
    """The characters that structure a file. The defaults apply when there is no UNA."""

    component: str = ":"
    element: str = "+"
    decimal: str = "."
    release: str | None = "?"
    """Escape character, or None when UNA leaves it blank (escaping switched off)."""
    reserved: str = " "
    """Repetition separator in syntax version 4. Kept, but not acted on."""
    terminator: str = "'"


@dataclass(frozen=True, slots=True)
class Element:
    """One data element. A simple element has one component, a composite has several."""

    components: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Segment:
    """One segment, such as BGM, with its values already unescaped and decoded."""

    tag: str
    elements: tuple[Element, ...]
    position: Position = field(compare=False)

    @classmethod
    def build(cls, tag: str, *elements: str | tuple[str, ...]) -> "Segment":
        """A new segment that doesn't come from a file. A tuple makes a composite."""
        made = (Element(e if isinstance(e, tuple) else (e,)) for e in elements)
        return cls(tag, tuple(made), Position(0, 0, 0))

    def value(self, element: int, component: int = 1) -> str:
        """The value at an EDIFACT position, counting from 1. Empty if it isn't there."""
        if element < 1 or component < 1:
            raise ValueError("element and component positions count from 1")
        if element > len(self.elements):
            return ""
        components = self.elements[element - 1].components
        return components[component - 1] if component <= len(components) else ""


@dataclass(frozen=True, slots=True)
class Message:
    """UNH to UNT. The trailer is None when the file has none."""

    header: Segment
    body: tuple[Segment, ...]
    trailer: Segment | None

    @property
    def segments(self) -> tuple[Segment, ...]:
        """Every segment from UNH to UNT, the ones UNT counts."""
        return (self.header, *self.body, *((self.trailer,) if self.trailer else ()))


@dataclass(frozen=True, slots=True)
class FunctionalGroup:
    """UNG to UNE: an optional layer between the interchange and its messages."""

    header: Segment
    messages: tuple[Message, ...]
    trailer: Segment | None


@dataclass(frozen=True, slots=True)
class Interchange:
    """A whole file, UNB to UNZ."""

    service_chars: ServiceChars
    has_una: bool
    charset: str
    """The syntax identifier from UNB, such as UNOC."""
    header: Segment
    content: tuple[FunctionalGroup | Message, ...]
    """Groups and ungrouped messages, in file order."""
    trailer: Segment | None

    @property
    def groups(self) -> tuple[FunctionalGroup, ...]:
        return tuple(item for item in self.content if isinstance(item, FunctionalGroup))

    @property
    def messages(self) -> tuple[Message, ...]:
        """Every message in file order, whether or not it sits in a group."""
        return tuple(self._iter_messages())

    def _iter_messages(self) -> Iterator[Message]:
        for item in self.content:
            if isinstance(item, FunctionalGroup):
                yield from item.messages
            else:
                yield item
