"""Checks the values inside one segment: present, right type, right length, known code."""

import re
from collections.abc import Iterator, Mapping

from edi_core.errors import ErrorCode, Issue
from edi_core.specs import ElementSpec, SegmentSpec, ValueSpec
from edi_core.tree import Element, Segment

CODE_LIST = "1131"  # code list qualifier
CODE_AGENCY = "3055"  # code list responsible agency, coded
UN_ECE = "6"  # the agency whose lists the directory holds

type Codes = Mapping[str, Mapping[str, str]]


def check_content(
    segment: Segment, spec: SegmentSpec, codes: Codes, decimal_marks: str
) -> Iterator[Issue]:
    """Compare a segment with its specification."""
    for number, element_spec in enumerate(spec.elements, start=1):
        element = segment.elements[number - 1] if number <= len(segment.elements) else Element(())
        if not _filled(element):
            if element_spec.mandatory:
                yield _missing(segment, element_spec.ref, element_spec.name, number, 1)
            continue
        checked_codes = codes if uses_un_codes(element, element_spec) else {}
        for position, value_spec in enumerate(element_spec.components, start=1):
            value = segment.value(number, position)
            if value.strip():
                yield from _check_value(
                    segment,
                    value,
                    value_spec,
                    number,
                    position,
                    codes,
                    checked_codes,
                    decimal_marks,
                )
            elif value_spec.mandatory:
                yield _missing(segment, value_spec.ref, value_spec.name, number, position)
        for position in range(len(element_spec.components) + 1, len(element.components) + 1):
            if segment.value(number, position).strip():
                yield Issue(
                    ErrorCode.TOO_MANY_VALUES,
                    f"{segment.tag} element {number} has more than "
                    f"{len(element_spec.components)} component(s)",
                    segment.position,
                    segment.tag,
                    number,
                    position,
                )
                break
    for number in range(len(spec.elements) + 1, len(segment.elements) + 1):
        if _filled(segment.elements[number - 1]):
            yield Issue(
                ErrorCode.TOO_MANY_VALUES,
                f"{segment.tag} has more than {len(spec.elements)} element(s)",
                segment.position,
                segment.tag,
                number,
            )
            break


def uses_un_codes(element: Element, spec: ElementSpec) -> bool:
    """False for service composites, and if the sender names another list for this code."""
    if spec.ref.startswith("S"):
        return False  # partner and message identifiers, which each pair of partners agrees on
    marks = {
        part.ref: value.strip()
        for part, value in zip(spec.components, element.components, strict=False)
        if part.ref in (CODE_LIST, CODE_AGENCY) and value.strip()
    }
    return not marks or marks == {CODE_AGENCY: UN_ECE}


def _check_value(
    segment: Segment,
    value: str,
    spec: ValueSpec,
    element: int,
    component: int,
    all_codes: Codes,
    checked_codes: Codes,
    decimal_marks: str,
) -> Iterator[Issue]:
    def issue(code: ErrorCode, problem: str) -> Issue:
        return Issue(
            code,
            f"{segment.tag} {spec.name} ({spec.ref}) {problem}",
            segment.position,
            segment.tag,
            element,
            component,
        )

    if "\x00" in value:
        # In no character set is this text, and databases refuse to store it.
        yield issue(ErrorCode.INVALID_CHARACTER, "holds a zero byte, which is not text")
        return
    shown = f"{value[:20]!r}"
    length = len(value)
    if spec.format.kind == "n":
        marks = re.escape(decimal_marks)
        if not re.fullmatch(rf"-?[0-9]+(?:[{marks}][0-9]+)?", value):
            yield issue(ErrorCode.INVALID_TYPE, f"must be a number, not {shown}")
            return
        length = sum(char.isdigit() for char in value)  # signs and decimal marks don't count
    elif spec.format.kind == "a" and any(char.isdigit() for char in value):
        yield issue(ErrorCode.INVALID_TYPE, f"must not contain digits, but is {shown}")
        return

    limit = spec.format.length
    if length > limit:
        yield issue(ErrorCode.TOO_LONG, f"has {length} characters, but only {limit} are allowed")
    elif spec.format.fixed and length < limit:
        yield issue(ErrorCode.TOO_SHORT, f"has {length} characters, but needs {limit}")
    else:
        names = (all_codes if spec.ref == CODE_AGENCY else checked_codes).get(spec.ref)
        if names is not None and value not in names:
            yield issue(ErrorCode.UNKNOWN_CODE, f"has the unknown code {shown}")


def _filled(element: Element) -> bool:
    return any(value.strip() for value in element.components)


def _missing(segment: Segment, ref: str, name: str, element: int, component: int) -> Issue:
    return Issue(
        ErrorCode.MISSING_ELEMENT,
        f"{segment.tag} has no value for {name} ({ref})",
        segment.position,
        segment.tag,
        element,
        component,
    )
