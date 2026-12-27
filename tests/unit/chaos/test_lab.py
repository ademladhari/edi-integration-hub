"""When a fault counts as over."""

from lab import time_to_calm


async def test_calm_only_counts_when_it_lasts() -> None:
    """Right after a restart nothing is late yet, although nothing works."""
    answers = iter([True, True, False, False, *[True] * 1000])

    async def check() -> bool:
        return next(answers)

    took = await time_to_calm(check, hold=0.2, limit=5, pause=0.05)
    assert took is not None
    assert 0.18 <= took < 0.4, "from the start until the last calm stretch began"


async def test_it_gives_up() -> None:
    async def check() -> bool:
        return False

    assert await time_to_calm(check, hold=0.05, limit=0.1, pause=0.01) is None
