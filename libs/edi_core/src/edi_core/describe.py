"""Puts official names on a segment: every element, component and code."""

from dataclasses import dataclass

from edi_core.content import CODE_AGENCY, uses_un_codes
from edi_core.specs import Directory, ElementSpec, ValueSpec
from edi_core.tree import Element, Segment

UNKNOWN = "(no official name)"


@dataclass(frozen=True, slots=True)
class DescribedValue:
    ref: str
    """Data element number, such as 1004. "?" if the directory doesn't know the place."""
    name: str
    value: str
    meaning: str
    """What a code stands for. Empty if the value isn't a code of a UN list."""


@dataclass(frozen=True, slots=True)
class DescribedSegment:
    segment: Segment
    name: str
    elements: tuple[tuple[DescribedValue, ...], ...]


def describe(segment: Segment, directory: Directory) -> DescribedSegment:
    """Works for any segment, also for one that breaks the rules."""
    spec = directory.segments.get(segment.tag)
    elements = []
    for number, element in enumerate(segment.elements, start=1):
        known = spec.elements[number - 1] if spec and number <= len(spec.elements) else None
        elements.append(
            tuple(
                _value(value, position, known, element, directory)
                for position, value in enumerate(element.components)
            )
        )
    name = _sentence_case(spec.name) if spec else "not in the directory"
    return DescribedSegment(segment, name, tuple(elements))


def _value(
    value: str, position: int, spec: ElementSpec | None, element: Element, directory: Directory
) -> DescribedValue:
    if spec is None or position >= len(spec.components):
        return DescribedValue("?", UNKNOWN, value, "")
    part = spec.components[position]
    meaning = _meaning(value, part, spec, element, directory)
    return DescribedValue(part.ref, _sentence_case(part.name), value, meaning)


def _meaning(
    value: str, part: ValueSpec, spec: ElementSpec, element: Element, directory: Directory
) -> str:
    """The official name of a code. Empty if it comes from a list that isn't the UN's."""
    in_composite = spec.composite and not spec.ref.startswith("S")
    if in_composite and part.ref != CODE_AGENCY and not uses_un_codes(element, spec):
        return ""
    return directory.codes.get(part.ref, {}).get(value, "")


def _sentence_case(name: str) -> str:
    """The directory writes some names in capitals."""
    return name.capitalize() if name.isupper() else name
