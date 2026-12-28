"""The picture that compares two runs."""

from xml.etree import ElementTree

import pytest

from compare import draw, nice_step


def minutes(p95: float, delivered: int, last: int) -> list[dict[str, str]]:
    return [
        {"delivered": str(delivered), "p95": str(p95) if minute < 75 else ""}
        for minute in range(last)
    ]


def test_both_runs_are_drawn_and_named() -> None:
    picture = ElementTree.fromstring(
        draw({"old": minutes(8, 1800, 90), "new": minutes(4, 2400, 80)})
    )
    texts = [node.text for node in picture.iter() if node.text]
    assert (texts.count("old"), texts.count("new")) == (2, 2), "once in each chart"
    lines = [node for node in picture.iter() if node.get("stroke-width") == "2"]
    assert len(lines) == 4
    slow, fast = (float(line.get("d", "").split()[-1]) for line in lines[:2])
    assert slow < fast, "the longer time is drawn higher up"


@pytest.mark.parametrize(
    ("highest", "step"), [(0.5, 1), (4.9, 1), (11.5, 5), (42, 10), (1100, 500)]
)
def test_grid_lines_have_round_numbers(highest: float, step: float) -> None:
    assert nice_step(highest) == step
