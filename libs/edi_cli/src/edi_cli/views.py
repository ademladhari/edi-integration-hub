"""How the edi command shows a file: as JSON, as indented segments, or in plain words."""

from collections.abc import Iterator
from typing import Any

from edi_core import (
    Directory,
    Element,
    FunctionalGroup,
    Interchange,
    Issue,
    Message,
    Segment,
    ServiceChars,
)
from edi_core.content import CODE_AGENCY, uses_un_codes
from edi_core.serializer import write_segment
from edi_core.specs import ElementSpec, ValueSpec
from edi_core.structure import Group, group_segments

# --- JSON -----------------------------------------------------------------------------------


def as_json(tree: Interchange) -> dict[str, Any]:
    """The whole tree. Each segment's elements are lists of components."""
    chars = tree.service_chars
    return {
        "charset": tree.charset,
        "has_una": tree.has_una,
        "service_chars": {name: getattr(chars, name) for name in ServiceChars.__slots__},
        "header": _segment_json(tree.header),
        "content": [
            _group_json(item) if isinstance(item, FunctionalGroup) else _message_json(item)
            for item in tree.content
        ],
        "trailer": _segment_json(tree.trailer),
    }


def _group_json(group: FunctionalGroup) -> dict[str, Any]:
    return {
        "type": "group",
        "header": _segment_json(group.header),
        "messages": [_message_json(message) for message in group.messages],
        "trailer": _segment_json(group.trailer),
    }


def _message_json(message: Message) -> dict[str, Any]:
    return {
        "type": "message",
        "header": _segment_json(message.header),
        "body": [_segment_json(segment) for segment in message.body],
        "trailer": _segment_json(message.trailer),
    }


def _segment_json(segment: Segment | None) -> dict[str, Any] | None:
    if segment is None:
        return None
    place = segment.position
    return {
        "tag": segment.tag,
        "elements": [list(element.components) for element in segment.elements],
        "position": {"segment": place.segment, "line": place.line, "offset": place.offset},
    }


# --- Indented segments ----------------------------------------------------------------------


def pretty(tree: Interchange, directory: Directory) -> Iterator[str]:
    """One segment per line, numbered, and indented by how deep it is nested."""
    segments = list(_with_depth(tree, directory))
    width = len(str(len(segments)))
    for segment, depth in segments:
        text = write_segment(segment, tree.service_chars)
        yield f"{segment.position.segment:>{width}}  {'  ' * depth}{text}"


def _with_depth(tree: Interchange, directory: Directory) -> Iterator[tuple[Segment, int]]:
    yield tree.header, 0
    for item in tree.content:
        if isinstance(item, FunctionalGroup):
            yield item.header, 1
            for message in item.messages:
                yield from _message_with_depth(message, directory, 2)
            if item.trailer:
                yield item.trailer, 1
        else:
            yield from _message_with_depth(item, directory, 1)
    if tree.trailer:
        yield tree.trailer, 0


def _message_with_depth(
    message: Message, directory: Directory, base: int
) -> Iterator[tuple[Segment, int]]:
    spec = directory.messages.get(message.header.value(2))
    levels = _levels(group_segments(message, spec.structure)) if spec else {}
    depth = 1
    for segment in message.segments:
        if segment is message.header or segment is message.trailer:
            yield segment, base
            continue
        # A segment without a legal place stays at the level of the one before it.
        depth = levels.get(segment.position.segment, depth)
        yield segment, base + depth


def _levels(group: Group, depth: int = 1) -> dict[int, int]:
    """Segment number to depth. A group's first segment stands one level above the rest."""
    levels: dict[int, int] = {}
    for index, child in enumerate(group.children):
        if isinstance(child, Group):
            levels |= _levels(child, depth + (1 if group.number else 0))
        else:
            levels[child.position.segment] = depth if index == 0 or not group.number else depth + 1
    return levels


# --- Plain words ----------------------------------------------------------------------------


def explain(tree: Interchange, directory: Directory) -> Iterator[str]:
    """Every value with its official name, and every code with its meaning."""
    for segment, _ in _with_depth(tree, directory):
        spec = directory.segments.get(segment.tag)
        name = _sentence_case(spec.name) if spec else "not in the directory"
        yield f"{segment.tag}  {name}  (line {segment.position.line})"
        yield from _explain_values(segment, directory)
        yield ""


def _explain_values(segment: Segment, directory: Directory) -> Iterator[str]:
    spec = directory.segments.get(segment.tag)
    for number, element in enumerate(segment.elements, start=1):
        known = spec.elements[number - 1] if spec and number <= len(spec.elements) else None
        for position, value in enumerate(element.components, start=1):
            if not value:
                continue
            if known is None or position > len(known.components):
                yield f"     {'?':>4}  {'(no official name)':<40}  {value}"
                continue
            part = known.components[position - 1]
            meaning = _meaning(value, part, known, element, directory)
            shown = f"{value}  = {meaning}" if meaning else value
            yield f"     {part.ref:>4}  {_sentence_case(part.name):<40}  {shown}"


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


# --- Issues ---------------------------------------------------------------------------------


def describe_issue(issue: Issue, file: str, source: str) -> Iterator[str]:
    """One problem as `file:line: level: text`, then the segment it is about."""
    place = f"segment {issue.position.segment}"
    if issue.element:
        place += f", element {issue.element}"
        place += f", component {issue.component}" if issue.component else ""
    yield f"{file}:{issue.position.line}: {issue.severity}: {issue.message}"
    yield f"    {issue.code} at {place}"
    if source:
        yield f"    {source}"
