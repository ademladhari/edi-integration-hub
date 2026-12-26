"""Selectors: how a mapping points at one value of a message.

    BGM 2                  segment BGM, element 2
    DTM[137] 1.2           the DTM with qualifier 137, element 1, component 2
    PIA[2.2=SA] 2.1        the PIA whose element 2, component 2 is SA
    TAX[7]/MOA[124] 1.2    in the group that starts with TAX 7, the MOA with qualifier 124

The qualifier is the segment's first value unless another place is named. A selector sees the
segments of its own group and the first segments of the groups directly below it, but nothing
deeper. So a date of the header can never be taken from an order line by accident.
"""

import re
from collections.abc import Iterator
from dataclasses import dataclass

from edi_core import Group, Segment

type Place = tuple[int, int]
"""Element and component, counted from 1."""

_STEP = re.compile(r"([A-Z]{3})(?:\[([^\]]+)\])?")
_PLACE = re.compile(r"([1-9][0-9]?)(?:\.([1-9][0-9]?))?")


class SelectorError(ValueError):
    """The text isn't a selector."""


@dataclass(frozen=True, slots=True)
class Step:
    tag: str
    conditions: tuple[tuple[Place, str], ...] = ()

    def matches(self, segment: Segment) -> bool:
        return segment.tag == self.tag and all(
            segment.value(*place).strip() == value for place, value in self.conditions
        )

    def groups(self, group: Group) -> Iterator[Group]:
        """The groups directly below that start with this segment."""
        return (found for found in group.groups(self.tag) if self.matches(found.trigger))

    def segments(self, group: Group) -> Iterator[Segment]:
        for child in group.children:
            segment = child if isinstance(child, Segment) else child.trigger
            if self.matches(segment):
                yield segment


@dataclass(frozen=True, slots=True)
class Path:
    """Steps from one group down to others, such as CPS/LIN."""

    steps: tuple[Step, ...]

    @classmethod
    def read(cls, text: str) -> "Path":
        return cls(tuple(_read_step(step, text) for step in text.split("/")))

    def groups(self, group: Group) -> list[Group]:
        found = [group]
        for step in self.steps:
            found = [below for one in found for below in step.groups(one)]
        return found


@dataclass(frozen=True, slots=True)
class Selector:
    path: Path
    segment: Step
    place: Place

    @classmethod
    def read(cls, text: str) -> "Selector":
        path, _, place = text.rpartition(" ")
        if not path:
            raise SelectorError(f"{text!r} needs a segment, a space and a place, like 'BGM 2'")
        *steps, segment = Path.read(path.strip()).steps
        return cls(Path(tuple(steps)), segment, _read_place(place, text))

    def find(self, group: Group) -> tuple[Segment, str] | None:
        """The first matching segment that has a value there, and the value."""
        for scope in self.path.groups(group):
            for segment in self.segment.segments(scope):
                if value := segment.value(*self.place).strip():
                    return segment, value
        return None


def _read_step(step: str, text: str) -> Step:
    found = _STEP.fullmatch(step)
    if not found:
        raise SelectorError(f"{step!r} isn't a segment, like DTM or DTM[137]")
    conditions = []
    for condition in (found[2] or "").split(",") if found[2] else []:
        place, equals, value = condition.rpartition("=")
        conditions.append((_read_place(place, text) if equals else (1, 1), value.strip()))
    return Step(found[1], tuple(conditions))


def _read_place(place: str, text: str) -> Place:
    found = _PLACE.fullmatch(place.strip())
    if not found:
        raise SelectorError(f"{place!r} in {text!r} isn't a place, like 2 or 1.2")
    return int(found[1]), int(found[2] or 1)
