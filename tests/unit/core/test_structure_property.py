"""Any message built by following an official structure must pass the structure check."""

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from edi_core import Directory, Message, Position, Segment
from edi_core.specs import GroupItem, Item
from edi_core.structure import check_structure


def legal_tags(draw: st.DrawFn, items: tuple[Item, ...]) -> list[str]:
    """Walk the structure and choose, place by place, how often each one is used."""
    tags: list[str] = []
    for item in items:
        most = min(item.max, 3)
        # Mostly skip optional places, so that messages stay small but reach every corner.
        used = draw(st.sampled_from([0, 0, 0, 1, most])) if not item.mandatory else 1
        for _ in range(used):
            tags += legal_tags(draw, item.items) if isinstance(item, GroupItem) else [item.tag]
    return tags


@st.composite
def legal_messages(draw: st.DrawFn, structure: tuple[Item, ...]) -> Message:
    tags = legal_tags(draw, structure)
    segments = [Segment(tag, (), Position(i, i, i)) for i, tag in enumerate(tags, start=1)]
    return Message(segments[0], tuple(segments[1:-1]), segments[-1])


@pytest.mark.parametrize("name", ["CONTRL", "DESADV", "INVOIC", "ORDERS"])
@settings(suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large], deadline=None)
@given(data=st.data())
def test_legal_messages_have_no_structure_issues(
    name: str, data: st.DataObject, directory: Directory
) -> None:
    structure = directory.messages[name].structure
    message = data.draw(legal_messages(structure))
    issues = check_structure(message, structure)
    assert [str(issue) for issue in issues] == [], [segment.tag for segment in message.segments]
