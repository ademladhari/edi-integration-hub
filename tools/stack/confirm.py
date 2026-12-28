"""Plays the partners for what we send them: takes files out of the outbox and answers with CONTRL.

    make confirm
    make confirm PARTNER=partner-a REFUSE=1

A real partner's system does this by itself. Without it, OutboundNotAcknowledged comes some hours
after every order.
"""

import argparse
import asyncio
import sys
from datetime import datetime

import asyncssh

from edi_core import (
    Directory,
    ErrorCode,
    Issue,
    acknowledge,
    load_directory,
    parse,
    serialize,
)
from keys import ROOT, read_env
from send import log_in, upload


def answer(data: bytes, directory: Directory, now: datetime, refuse: bool = False) -> bytes:
    """The CONTRL that a partner sends for a message of ours."""
    file = parse(data)
    issues = []
    if refuse:
        start = file.messages[0].body[0]
        text = "a partner that can't read our order responses"
        issues.append(Issue(ErrorCode.UNKNOWN_CODE, text, start.position, start.tag, 3, 1))
    # Their own number for this answer: at most 14 characters, and new for every file of ours.
    reference = f"C{file.header.value(5)}"
    made = acknowledge(file, issues, directory, reference, now)
    assert made is not None  # only a CONTRL gets no answer
    return serialize(made)


async def confirm(sftp: asyncssh.SFTPClient, directory: Directory, refuse: bool = False) -> int:
    """Answer every order response in the outbox. Returns how many there were."""
    names = sorted(str(name) for name in await sftp.listdir("/outbox"))
    found = [name for name in names if name.startswith("ORDRSP_") and name.endswith(".edi")]
    for name in found:
        async with sftp.open(f"/outbox/{name}", "rb") as remote:
            data: object = await remote.read()
        assert isinstance(data, bytes)
        # First the answer, then the deletion: like the hub, never the other way round.
        reply = answer(data, directory, datetime.now(), refuse)
        await upload(sftp, name.replace("ORDRSP_", "CONTRL_"), reply)
        await sftp.remove(f"/outbox/{name}")
    return len(found)


async def confirm_all(partners: list[str], refuse: bool = False) -> int:
    env = read_env(ROOT / ".env")
    directory = load_directory(ROOT / "specs")
    total = 0
    for partner in partners or env["SFTP_PARTNERS"].split():
        async with log_in(partner, int(env["SFTP_PORT"])) as sftp:
            total += await confirm(sftp, directory, refuse)
    return total


def main() -> int:
    parser = argparse.ArgumentParser(description="Answer our order responses as the partners do.")
    parser.add_argument("partners", nargs="*", help="all of them, if none is named")
    parser.add_argument("--refuse", action="store_true", help="answer that they can't use the file")
    options = parser.parse_args()
    total = asyncio.run(confirm_all(options.partners, options.refuse))
    print(f"{'refused' if options.refuse else 'confirmed'} {total} order responses")
    return 0


if __name__ == "__main__":
    sys.exit(main())
