"""Files in, and none lost or doubled when the intake container is killed."""

import asyncio

from tests.e2e.conftest import SAMPLES, Partner, Stack, eventually

FILES = 300


def orders(run: str, count: int) -> dict[str, bytes]:
    """Orders with numbers of their own, `run-0` and so on."""
    sample = (SAMPLES / "valid" / "messages" / "orders.edi").read_bytes()
    assert sample.count(b"ORD0001") == 2
    return {
        f"{run}-{n}.edi": sample.replace(b"ORD0001", f"{run[1:8]}{n}".encode()).replace(
            b"PO-2026-1001", f"{run}-{n}".encode()
        )
        for n in range(count)
    }


async def test_a_file_uploaded_twice_gives_one_duplicate(
    stack: Stack, partner_a: Partner, run: str
) -> None:
    ((name, data),) = orders(run, 1).items()
    for copy in (name, f"again-{name}"):
        await partner_a.upload(copy, data)

        async def collected(copy: str = copy) -> None:
            assert copy not in await partner_a.files("/inbox", run)

        await eventually(collected)
    assert stack.statuses(run).pop("DUPLICATE") == 1

    async def both_have_the_number() -> None:
        found = stack.rows("SELECT id FROM messages WHERE document_number = %s", f"{run}-0")
        assert len(found) == 2

    await eventually(both_have_the_number)
    assert len(await partner_a.files("/inbox/processed", run)) == 2


async def test_a_killed_intake_loses_no_file_and_takes_none_twice(
    stack: Stack, partner_a: Partner, run: str
) -> None:
    stack.compose("stop", "intake")
    await partner_a.upload_all(orders(run, FILES))
    stack.compose("start", "intake")

    async def part_way() -> int:
        done = len(await partner_a.files("/inbox/processed", run))
        assert done > 20
        return done

    done_before_kill = []
    for _ in range(2):
        done_before_kill.append(await eventually(part_way))
        stack.compose("kill", "--signal", "KILL", "intake")
        await asyncio.sleep(0.5)
        stack.compose("start", "intake")
    assert done_before_kill[0] < FILES, "it was finished before the kill, so nothing was tested"

    async def all_collected() -> None:
        assert await partner_a.files("/inbox", run) == []

    await eventually(all_collected)
    assert len(await partner_a.files("/inbox/processed", run)) == FILES
    counts = stack.rows(
        "SELECT count(*) AS files, count(DISTINCT i.sha256) AS contents,"
        " count(i.duplicate_of) AS duplicates, count(m.id) AS messages"
        " FROM interchanges i JOIN messages m ON m.interchange_id = i.id AND m.position = 1"
        " WHERE i.source_name LIKE %s",
        f"{run}%",
    )
    assert counts == [{"files": FILES, "contents": FILES, "duplicates": 0, "messages": FILES}]
