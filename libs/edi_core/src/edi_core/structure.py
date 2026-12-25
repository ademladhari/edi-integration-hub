"""Checks the order and number of segments in a message, and sorts them into their groups.

A message type is a list of places that must be walked from top to bottom, and some places are
groups with a list of their own. For each segment, the walker looks for the next place that
takes it: first the current place again, then the rest of the current group, then a repeat of
that group, then outwards. The first match wins, which is the rule EDIFACT itself uses.
"""

from collections.abc import Iterator
from dataclasses import dataclass, field

from edi_core.errors import ErrorCode, Issue
from edi_core.specs import GroupItem, Item
from edi_core.tree import Message, Segment


@dataclass(slots=True)
class Group:
    """One occurrence of a segment group, such as an order line with its quantity and price."""

    number: int
    """Group number in the message structure. 0 is the message itself."""
    children: list["Segment | Group"] = field(default_factory=list)

    def segments(self, tag: str) -> list[Segment]:
        """Segments directly in this group, not in a group below it."""
        return [c for c in self.children if isinstance(c, Segment) and c.tag == tag]

    def groups(self, trigger: str) -> list["Group"]:
        """Groups directly below this one that start with the given segment."""
        return [c for c in self.children if isinstance(c, Group) and c.trigger.tag == trigger]

    @property
    def trigger(self) -> Segment:
        """The segment that starts the group."""
        first = self.children[0]
        assert isinstance(first, Segment)
        return first

    def walk(self) -> Iterator["Group"]:
        """This group and every group below it, in message order."""
        yield self
        for child in self.children:
            if isinstance(child, Group):
                yield from child.walk()


@dataclass(slots=True)
class _Level:
    """Where the walker stands in one list of places."""

    items: tuple[Item, ...]
    group: Group
    index: int = 0
    count: int = 1
    """How often the current place has been used. A list is entered by its first segment."""


@dataclass(slots=True)
class _Walk:
    levels: list[_Level]
    issues: list[Issue] = field(default_factory=list)


def check_structure(message: Message, structure: tuple[Item, ...]) -> list[Issue]:
    """Problems with segment order and repeats, for a message whose type is known."""
    return _walk(message, structure)[1]


def group_segments(message: Message, structure: tuple[Item, ...]) -> Group:
    """The message as a tree of groups. Segments that have no legal place are left out."""
    return _walk(message, structure)[0]


def _walk(message: Message, structure: tuple[Item, ...]) -> tuple[Group, list[Issue]]:
    root = Group(0, [message.header])
    walk = _Walk([_Level(structure, root)])
    known_tags = set(_tags(structure))
    last = message.header
    for segment in message.segments[1:]:
        if segment.tag not in known_tags:
            walk.issues.append(
                _issue(
                    ErrorCode.UNKNOWN_SEGMENT,
                    f"{segment.tag} is not part of this message type",
                    segment,
                )
            )
        elif not _take(walk, segment):
            _report_out_of_place(walk, segment)
        last = segment

    if message.trailer:
        return root, walk.issues
    # Without UNT nothing marks the end, so check here what is still missing. The envelope
    # check already reports UNT itself.
    for level in reversed(walk.levels):
        _report_missing(walk, level.items[level.index + 1 :], last, "the end", last)
    return root, [issue for issue in walk.issues if issue.tag != "UNT"]


def _take(walk: _Walk, segment: Segment) -> bool:
    """Move to the next place that takes this segment. False if there is none."""
    for depth in range(len(walk.levels) - 1, -1, -1):
        level = walk.levels[depth]
        for index in range(level.index, len(level.items)):
            item = level.items[index]
            used = level.count if index == level.index else 0
            if item.tag == segment.tag and used < item.max:
                _move(walk, depth, index, segment)
                return True
    return False


def _move(walk: _Walk, depth: int, index: int, segment: Segment) -> None:
    """Go to a place, and report every mandatory place that is passed on the way."""
    while len(walk.levels) - 1 > depth:
        left = walk.levels.pop()
        _report_missing(walk, left.items[left.index + 1 :], segment, segment.tag)
    level = walk.levels[depth]
    if index == level.index:
        level.count += 1
    else:
        _report_missing(walk, level.items[level.index + 1 : index], segment, segment.tag)
        level.index, level.count = index, 1
    item = level.items[index]
    if isinstance(item, GroupItem):
        group = Group(item.number, [segment])
        level.group.children.append(group)
        walk.levels.append(_Level(item.items, group))
    else:
        level.group.children.append(segment)


def _report_missing(
    walk: _Walk,
    passed: tuple[Item, ...],
    segment: Segment,
    before: str,
    previous: Segment | None = None,
) -> None:
    """Report mandatory places that were passed. By default the gap is just before `segment`."""
    after = previous.position.segment if previous else segment.position.segment - 1
    for item in passed:
        if item.mandatory:
            walk.issues.append(
                Issue(
                    ErrorCode.MISSING_SEGMENT,
                    f"{_describe(item)} is mandatory and missing before {before}",
                    segment.position,
                    item.tag,
                    after=after,
                )
            )


def _report_out_of_place(walk: _Walk, segment: Segment) -> None:
    """Say why no place takes this segment: a full place, or one that was already passed."""
    for depth in range(len(walk.levels) - 1, -1, -1):
        level = walk.levels[depth]
        item = level.items[level.index]
        is_trigger = depth > 0 and level.index == 0
        if item.tag != segment.tag or is_trigger:
            continue  # a second trigger is a repeat of its whole group, one level up
        # Report a full place once, then accept the rest so that they don't look misplaced.
        if level.count == item.max:
            grouped = isinstance(item, GroupItem)
            walk.issues.append(
                _issue(
                    ErrorCode.TOO_MANY_GROUPS if grouped else ErrorCode.TOO_MANY_SEGMENTS,
                    f"{_describe(item)} may occur at most {item.max} times here",
                    segment,
                )
            )
        _move(walk, depth, level.index, segment)
        return

    # One mistake, one error: a segment that comes too late was reported as missing before.
    for issue in walk.issues:
        if issue.code is ErrorCode.MISSING_SEGMENT and issue.tag == segment.tag:
            walk.issues.remove(issue)
            break
    walk.issues.append(
        _issue(ErrorCode.WRONG_ORDER, f"{segment.tag} is not allowed at this place", segment)
    )


def _describe(item: Item) -> str:
    return f"segment group {item.number} ({item.tag})" if isinstance(item, GroupItem) else item.tag


def _tags(items: tuple[Item, ...]) -> Iterator[str]:
    for item in items:
        if isinstance(item, GroupItem):
            yield from _tags(item.items)
        else:
            yield item.tag


def _issue(code: ErrorCode, message: str, segment: Segment) -> Issue:
    return Issue(code, message, segment.position, segment.tag)
