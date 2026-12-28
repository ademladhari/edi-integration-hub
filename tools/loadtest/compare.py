"""Draws two runs of the load test into one picture: docs/results/load-test/comparison.svg.

uv run python tools/loadtest/compare.py before after

The first chart shows the steady hour. The second one shows the rush, and the time until the queue
was empty.
"""

import argparse
import csv
import sys
from collections.abc import Iterable
from pathlib import Path

RESULTS = Path(__file__).resolve().parents[2] / "docs" / "results" / "load-test"

WIDTH, LEFT, RIGHT = 900, 50, 90
CHART_HEIGHT, GAP = 200, 92
BLUE, ORANGE = "#257de0", "#f47230"
INK, QUIET, GRID = "#191919", "#666666", "#e4e4e4"

type Points = list[tuple[float, float]]


def main() -> int:
    parser = argparse.ArgumentParser(description="Draw two runs into one picture.")
    parser.add_argument("before")
    parser.add_argument("after")
    options = parser.parse_args()
    runs = {name: read_minutes(RESULTS / name) for name in (options.before, options.after)}
    (RESULTS / "comparison.svg").write_bytes(draw(runs).encode())
    return 0


def read_minutes(folder: Path) -> list[dict[str, str]]:
    with (folder / "minutes.csv").open(encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


def draw(runs: dict[str, list[dict[str, str]]]) -> str:
    hour: dict[str, Points] = {
        name: [(m, float(row["p95"])) for m, row in enumerate(rows) if 5 <= m < 65 and row["p95"]]
        for name, rows in runs.items()
    }
    # The last minute isn't a full one, so its number would say nothing.
    rush: dict[str, Points] = {
        name: [(m, float(row["delivered"]) / 60) for m, row in enumerate(rows[:-1]) if m >= 60]
        for name, rows in runs.items()
    }
    top = 44
    second = top + CHART_HEIGHT + GAP
    height = second + CHART_HEIGHT + 44
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {height}" '
        f'font-family="Segoe UI, Arial, sans-serif" font-size="12" role="img" '
        f'aria-label="The two runs compared, minute by minute">',
        f'<rect width="{WIDTH}" height="{height}" fill="#ffffff"/>',
        *chart(hour, top, "Steady hour: 95% of the messages arrived within, in seconds"),
        *chart(rush, second, "Rush from minute 65 to 75, and after: messages delivered per second"),
        "</svg>",
    ]
    return "\n".join(parts) + "\n"


def chart(lines: dict[str, Points], top: float, title: str) -> Iterable[str]:
    """One chart with a common scale, and each line's name at its end."""
    points = [point for line in lines.values() for point in line]
    first, last = min(x for x, _ in points), max(x for x, _ in points)
    step = nice_step(max(y for _, y in points))
    highest = step * (int(max(y for _, y in points) / step) + 1)
    bottom = top + CHART_HEIGHT

    def across(x: float) -> float:
        return round(LEFT + (x - first) / (last - first) * (WIDTH - LEFT - RIGHT), 1)

    def down(y: float) -> float:
        return round(bottom - y / highest * CHART_HEIGHT, 1)

    yield f'<text x="{LEFT}" y="{top - 18}" font-size="14" font-weight="600" fill="{INK}">'
    yield f"{title}</text>"
    for number in range(int(highest / step) + 1):
        y = down(number * step)
        yield f'<path d="M{LEFT} {y}H{WIDTH - RIGHT}" stroke="{GRID}"/>'
        yield f'<text x="{LEFT - 8}" y="{y + 4}" text-anchor="end" fill="{QUIET}">'
        yield f"{number * step:g}</text>"
    for minute in range(int(first), int(last) + 1, 5):
        yield f'<text x="{across(minute)}" y="{bottom + 18}" text-anchor="middle" '
        yield f'fill="{QUIET}">{minute}</text>'
    yield f'<text x="{WIDTH - RIGHT + 10}" y="{bottom + 18}" fill="{QUIET}">minute</text>'
    for (name, line), color in zip(lines.items(), (ORANGE, BLUE), strict=True):
        path = "L".join(f"{across(x)} {down(y)}" for x, y in line)
        yield f'<path d="M{path}" fill="none" stroke="{color}" stroke-width="2" '
        yield 'stroke-linejoin="round"/>'
        x, y = line[-1]
        yield f'<circle cx="{across(x)}" cy="{down(y)}" r="4" fill="{color}"/>'
        yield f'<text x="{across(x) + 9}" y="{down(y) + 4}" fill="{INK}">{name}</text>'


def nice_step(highest: float) -> float:
    """The distance between two grid lines, so that there are three to six of them."""
    return next(step for step in (1, 2, 5, 10, 20, 50, 100, 200, 500, 1000) if highest / step <= 5)


if __name__ == "__main__":
    sys.exit(main())
