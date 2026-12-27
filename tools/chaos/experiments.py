"""The nine failures. Each breaks one thing under steady traffic, and repairs it as an operator
would: with the steps of the runbook page for the alert that came.
"""

import asyncio
import random
import tempfile
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path

import yaml

from batches import write
from flows import make_trade
from keys import ROOT
from lab import CALM, Lab
from send import log_in
from stuck import connect, hand_on, stuck
from verify import database, unfinished

SMALL_ARCHIVE = """
x-small: &small
  environment: {HUB_ARCHIVE: /small-archive}
  volumes: ["small-archive:/small-archive"]
services:
  intake: *small
  processor: *small
  delivery: *small
  outbound: *small
  api: *small
volumes:
  small-archive:
    driver_opts: {type: tmpfs, device: tmpfs, o: "size=60m,uid=10001"}
"""
KILL = "import os, signal, sys; os.kill(int(sys.argv[1]), signal.SIGKILL)"


@dataclass(frozen=True, slots=True)
class Experiment:
    number: int
    title: str
    expected: str
    action: str
    run: Callable[[Lab], Awaitable[None]]
    rate: float = 5


# --- 1. The ERP is down ---------------------------------------------------------------------


async def erp_down(lab: Lab) -> None:
    await lab.compose("stop", "erp-mock")
    lab.note("the ERP is stopped")
    down = asyncio.create_task(asyncio.sleep(600))
    await lab.alert("DeadLetterNotEmpty", 300)
    lab.note("an operator reads DeadLetterNotEmpty: no answer from the ERP, so wait for it")
    await down
    await lab.compose("start", "erp-mock")
    lab.note("after ten minutes, the ERP is back")
    recovery = asyncio.create_task(lab.recovered())
    await lab.compose("up", "--detach", "--wait", "erp-mock")
    await resend_the_dead(lab)
    await recovery


async def resend_the_dead(lab: Lab) -> None:
    """The procedure "Resend dead messages": one first, then all, until none is left."""

    def resend(first_only: bool) -> int:
        with connect(lab.env) as api:
            ids = [item["id"] for item in stuck(api)["resend"]]
            return hand_on(api, "resend", ids[:1] if first_only else ids)

    if await asyncio.to_thread(resend, True):
        lab.note("resent a single dead message first, as the runbook says")
        await asyncio.sleep(5)
    total = quiet = 0
    while quiet < 5:  # those in their last tries may still die
        done = await asyncio.to_thread(resend, False)
        total += done
        quiet = 0 if done else quiet + 1
        await asyncio.sleep(0.2 if done else 2)
    lab.note(f"resent {total} more, a hundred at a time")


# --- 2. The processor is killed -------------------------------------------------------------


async def processor_killed(lab: Lab) -> None:
    for turn in range(1, 4):
        (container,) = (await lab.compose("ps", "--quiet", "processor")).split()
        pid = await lab.shell("docker", "inspect", "--format", "{{.State.Pid}}", container)
        # From outside, like the kernel does it when memory runs out. `docker kill` would count
        # as an operator's stop, and Docker wouldn't start it again.
        await lab.shell(
            *("docker", "run", "--rm", "--pid=host", "--privileged", "--entrypoint", "python"),
            *("edi-hub/services", "-c", KILL, pid.strip()),
        )
        lab.note(f"kill number {turn}, without any warning")
        if turn < 3:
            await asyncio.sleep(12)
    await lab.recovered()
    count = await lab.shell("docker", "inspect", "--format", "{{.RestartCount}}", container)
    lab.expect(int(count) >= 3, f"Docker started it again by itself, {count.strip()} times")


# --- 3 and 4. The database and the broker restart ---------------------------------------------


async def postgres_restarted(lab: Lab) -> None:
    await lab.compose("restart", "postgres")
    lab.note("PostgreSQL was restarted")
    await lab.recovered()


async def rabbitmq_restarted(lab: Lab) -> None:
    await lab.compose("restart", "rabbitmq")
    lab.note("RabbitMQ was restarted")
    await lab.recovered()


# --- 5. Damaged files -------------------------------------------------------------------------


def make_order(lab: Lab, mark: str, reference: str) -> tuple[str, bytes]:
    """An order of partner A that isn't part of the traffic. Returns its number and its file."""
    now = lab.generator.now
    trade = make_trade(lab.partners[0], f"{lab.run_name}{mark}", now.date(), random.Random(mark))
    data = write(lab.partners[0], [(trade.order, None)], reference, now, random.Random(1))
    return trade.order.number, data


async def damaged_files(lab: Lab) -> None:
    dice, wrong = random.Random(5), 0
    for n in range(20):
        _, data = make_order(lab, f"d{n}", f"D{lab.run_name}{n:02d}")
        if n % 2:
            data = data[: dice.randint(100, len(data) - 20)]
        else:
            noise = bytearray(data)
            for at in dice.sample(range(80, len(data)), 25):
                noise[at] = dice.randrange(256)
            data = bytes(noise)
        await lab.upload("partner-a", f"{lab.run_name}-damaged-{n}.edi", data)
    lab.note("uploaded ten files with random bytes in them, and ten that end too early")

    async def all_judged() -> bool:
        nonlocal wrong
        found = [await lab.statuses(f"{lab.run_name}-damaged-{n}.edi") for n in range(20)]
        wrong = sum(status != "REJECTED" for rows in found for status, _, _ in rows)
        return all(rows and all(row[0] != "RECEIVED" for row in rows) for rows in found)

    await lab.until(all_judged, 120, "a damaged file was not judged")
    lab.expect(wrong == 0, f"{20 - wrong} of 20 damaged files are rejected")
    await half_an_upload(lab)
    await careless_upload(lab)
    await lab.recovered()


async def half_an_upload(lab: Lab) -> None:
    number, data = make_order(lab, "h", f"H{lab.run_name}")
    name = f"{lab.run_name}-half.edi"
    async with log_in("partner-a", int(lab.env["SFTP_PORT"])) as sftp:
        async with sftp.open(f"/inbox/{name}.tmp", "wb") as remote:
            await remote.write(data[:300])
        lab.note("an upload stopped half way, still under its .tmp name")
        await asyncio.sleep(15)
        seen = await lab.statuses(name)
        lab.expect(not seen, "the hub doesn't touch it")
        async with sftp.open(f"/inbox/{name}.tmp", "wb") as remote:
            await remote.write(data)
        await sftp.posix_rename(f"/inbox/{name}.tmp", f"/inbox/{name}")
    lab.note("the partner uploads it again, completely")
    await arrives(lab, name, number)


async def careless_upload(lab: Lab) -> None:
    """Without the .tmp name, against our instructions. So the hub sees half a file."""
    number, data = make_order(lab, "c", f"K{lab.run_name}")
    name = f"{lab.run_name}-careless.edi"
    async with (
        log_in("partner-a", int(lab.env["SFTP_PORT"])) as sftp,
        sftp.open(f"/inbox/{name}", "wb") as remote,
    ):
        await remote.write(data[:300])
        lab.note("another partner system writes slowly, straight under the final name")
        await asyncio.sleep(8)
        await remote.write(data[300:])
    rows = await lab.statuses(name)
    lab.expect(
        [row[0] for row in rows] == ["REJECTED"], "the half file is rejected, not half processed"
    )
    await lab.upload("partner-a", name, data)
    lab.note("the partner sees the negative CONTRL and sends the file again")
    await arrives(lab, name, number)


async def arrives(lab: Lab, name: str, number: str) -> None:
    async def delivered() -> bool:
        rows = await lab.statuses(name)
        return bool(rows) and rows[-1][0] == "DELIVERED"

    await lab.until(delivered, 60, f"{name} was not delivered")
    lab.expect(await lab.in_erp(number) == 1, f"{number} is in the ERP exactly once")


# --- 6. Duplicates ----------------------------------------------------------------------------


async def duplicates(lab: Lab) -> None:
    number, data = make_order(lab, "u", f"U{lab.run_name}")
    first, second = f"{lab.run_name}-double.edi", f"{lab.run_name}-other-name.edi"
    await lab.upload("partner-a", first, data)
    await arrives(lab, first, number)
    await lab.upload("partner-a", first, data)
    lab.note("the same file, uploaded a second time")
    await lab.upload("partner-a", second, data)
    lab.note("the same interchange under another file name")

    async def both_there() -> bool:
        return len(await lab.statuses(first)) == 2 and len(await lab.statuses(second)) == 1

    await lab.until(both_there, 60, "the copies were not collected")
    copies = [(await lab.statuses(first))[1][0], (await lab.statuses(second))[0][0]]
    lab.expect(copies == ["DUPLICATE", "DUPLICATE"], "both are recognised as duplicates")

    number, data = make_order(lab, "r", f"R{lab.run_name}")
    names = [f"{lab.run_name}-race-{n}.edi" for n in range(5)]
    await asyncio.gather(*(lab.upload("partner-a", name, data) for name in names))
    lab.note("five copies of a new order at the same moment")

    async def one_delivered() -> bool:
        rows = [row[0] for name in names for row in await lab.statuses(name)]
        return sorted(rows) == ["DELIVERED", *["DUPLICATE"] * 4]

    await lab.until(one_delivered, 60, "not one original and four duplicates")
    lab.expect(await lab.in_erp(number) == 1, "one of them is the original, the ERP has it once")
    await lab.recovered()


# --- 7. The archive's disk is full ------------------------------------------------------------


async def archive_full(lab: Lab) -> None:
    services = tuple(yaml.safe_load(SMALL_ARCHIVE)["services"])
    readers = [name for name in services if name != "intake"]
    with tempfile.TemporaryDirectory() as folder:
        extra = str(Path(folder) / "small-archive.yml")
        Path(extra).write_text(SMALL_ARCHIVE, "utf-8")
        await lab.compose("stop", "intake")
        await lab.until(lambda: nothing_is_open(lab), 120, "messages are still on their way")
        await lab.compose("up", "--detach", "--wait", "--no-deps", *readers, extra=extra)
        # Despatch advices are compared with the orders of the last minutes, so those come along.
        copy = (
            "cd /data/archive && find . -type f -mmin -5 -exec cp --parents {} /small-archive ';'"
        )
        await in_the_archive(lab, copy, extra)
        await lab.compose("up", "--detach", "--wait", "--no-deps", "intake", extra=extra)
        lab.note("the archive is now on a disk of 60 MB")
        await asyncio.sleep(20)
        await in_the_archive(lab, "cat /dev/zero > /small-archive/filler; true", extra)
        lab.note("the disk is full")
        try:
            await lab.alert("ArchiveDiskAlmostFull", 900)
            held = await lab.waiting()
            lab.expect(held > 0, f"nothing is accepted that can't be stored: {held} files wait")
        finally:
            await in_the_archive(lab, "rm -f /small-archive/filler", extra)
        lab.note("an operator freed what nobody needs (here: the file that filled the disk)")
        await lab.recovered()
        await asyncio.sleep(CALM)
        # Back to the real archive, and nothing may be missing there.
        await lab.compose("stop", "intake", extra=extra)
        await lab.until(lambda: nothing_is_open(lab), 120, "messages are still on their way")
        left = await in_the_archive(lab, "find /small-archive -name '*.tmp'", extra)
        lab.expect(not left.strip(), "the failed tries left no half-written files behind")
        await in_the_archive(lab, "cp -rn /small-archive/. /data/archive/", extra)
    await lab.compose("up", "--detach", "--wait", "--no-deps", *services)
    await lab.shell("docker", "volume", "rm", "edi-hub_small-archive")
    lab.note("back on the normal disk, with everything from the small one")


async def in_the_archive(lab: Lab, command: str, extra: str) -> str:
    """Run it as the user of the services, who owns the files."""
    user = ("exec", "-T", "--user", "hub", "processor", "sh", "-c", command)
    return await lab.compose(*user, extra=extra)


async def nothing_is_open(lab: Lab) -> bool:
    def ask() -> int:
        with database(lab.env) as connection:
            return unfinished(connection)

    return await asyncio.to_thread(ask) == 0


# --- 8. A broken mapping ----------------------------------------------------------------------


async def broken_mapping(lab: Lab) -> None:
    path = ROOT / "mappings" / "partners" / "partner-b" / "orders.yaml"
    good = path.read_bytes()
    broken = good.replace(b"QTY[21] 1.2", b"QTY[99] 1.2")
    assert broken != good
    try:
        path.write_bytes(broken)
        lab.note("a mapping with a wrong quantity code goes live for partner B")
        await lab.alert("MessagesFailed", 300)
        lab.note("an operator reads MessagesFailed, and opens a message on the dashboard")
        with connect(lab.env) as api:
            failed = stuck(api)["reprocess"]
        partners = {item["partner_id"] for item in failed}
        lab.expect(partners == {"partner-b"}, "only partner B is affected")
        event = (await lab.api("GET", f"/api/messages/{failed[0]['id']}"))["events"][-1]
        lab.note(f"the reason is there: {event['detail']['error']}")
    finally:
        path.write_bytes(good)
    lab.note("the last change is taken back. Nothing is restarted")
    recovery = asyncio.create_task(lab.recovered())
    await reprocess_the_failed(lab)
    await recovery


async def reprocess_the_failed(lab: Lab) -> None:
    """The procedure "Reprocess after a fix": one first, look at it, then the others."""
    with connect(lab.env) as api:
        first, *_ = stuck(api)["reprocess"]
        hand_on(api, "reprocess", [first["id"]])

    async def delivered() -> bool:
        found = await lab.api("GET", f"/api/messages/{first['id']}")
        return bool(found["status"] == "DELIVERED")

    await lab.until(delivered, 60, "the first reprocessed message was not delivered")
    lab.note("one message was reprocessed first, and is delivered")
    total = 0
    with connect(lab.env) as api:
        while ids := [item["id"] for item in stuck(api)["reprocess"]]:
            total += hand_on(api, "reprocess", ids)
            await asyncio.sleep(0.5)
    lab.note(f"then the other {total}")


# --- 9. The SFTP server is down ---------------------------------------------------------------


async def sftp_down(lab: Lab) -> None:
    await lab.compose("stop", "sftp")
    lab.note("the SFTP server is stopped")
    down = asyncio.create_task(asyncio.sleep(300))
    await lab.alert("SftpPollFailing", 600)
    lab.note("an operator reads SftpPollFailing: all partners, so it is the server")
    await down
    await lab.compose("restart", "sftp")  # what `make restart SERVICE=sftp` does
    lab.note("make restart SERVICE=sftp, after five minutes")
    await lab.recovered()


EXPERIMENTS = (
    Experiment(
        1, "The ERP is down for ten minutes",
        "Partners notice nothing. Messages are tried for a good minute, then they are dead, and an "
        "alert comes. After the ERP is back, resending delivers all of them, each one once.",
        "Stop the ERP, start it again after ten minutes, and follow the runbook.",
        erp_down,
    ),
    Experiment(
        2, "The processor is killed in the middle of its work",
        "Docker starts it again. RabbitMQ hands out the unfinished files once more, and each "
        "goes on where it stopped. No partner gets two answers.",
        "Kill the process three times, twelve seconds apart, at 20 messages a second.",
        processor_killed, rate=20,
    ),
    Experiment(
        3, "PostgreSQL is restarted",
        "Everything stands still for some seconds, and then goes on by itself.",
        "Restart the container.",
        postgres_restarted, rate=10,
    ),
    Experiment(
        4, "RabbitMQ is restarted",
        "The queues are on disk, so nothing in them is lost. The services connect again by "
        "themselves.",
        "Restart the container.",
        rabbitmq_restarted, rate=10,
    ),
    Experiment(
        5, "Corrupted, truncated and half-uploaded files",
        "Every damaged file is rejected with an answer. Half an upload isn't touched while it has "
        "its .tmp name. The traffic goes on.",
        "Upload ten files with random bytes, ten that end too early, one that stops half way, and "
        "one that is written slowly under its final name.",
        damaged_files,
    ),
    Experiment(
        6, "The same file twice, and the same interchange under a new name",
        "Every copy becomes a duplicate, and the ERP gets the order once. Also if five copies "
        "arrive at the same moment.",
        "Upload the copies.",
        duplicates,
    ),
    Experiment(
        7, "The disk of the archive is full",
        "Intake accepts nothing that it can't store. The files wait in the inboxes, and an alert "
        "comes. Once there is space, they are collected.",
        "Put the archive on a disk of 60 MB and fill it.",
        archive_full,
    ),
    Experiment(
        8, "A broken mapping goes live for partner B",
        "Partner B's orders fail, those of partner A don't. After the correction, reprocessing "
        "delivers all of them. Partner B has to send nothing again.",
        "Change a code in orders.yaml, wait for the alert, take it back, reprocess.",
        broken_mapping,
    ),
    Experiment(
        9, "The SFTP server is down for five minutes",
        "Partners can't upload and try again later, as their systems do. The hub does the same "
        "with its answers. An alert comes after about four minutes.",
        "Stop the server, and follow the runbook after five minutes.",
        sftp_down,
    ),
)  # fmt: skip
