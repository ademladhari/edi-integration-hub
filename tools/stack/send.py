"""Sends files to the hub like a partner does: uploads as .tmp, then renames (`make send`).

    uv run python tools/stack/send.py tests/samples/valid/messages/orders.edi
    uv run python tools/stack/send.py --partner partner-b --new my-order.edi

The hub recognises a file it already has and marks it as a duplicate. With --new, the copy gets a
control reference of its own, so it counts as a new file.
"""

import argparse
import asyncio
import re
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path

import asyncssh

from keys import ROOT, read_env

CONTROL_REFERENCE = re.compile(rb"(UNB\+(?:[^+']*\+){4})([^+':]+)")


def with_new_reference(data: bytes, reference: str) -> bytes:
    """Replace the control reference, which stands in UNB and again in UNZ."""
    found = CONTROL_REFERENCE.search(data)
    if not found:
        return data
    old, new = found[2], reference.encode()
    data = CONTROL_REFERENCE.sub(rb"\g<1>" + new, data, count=1)
    return re.sub(rb"(UNZ\+[^+']*\+)" + re.escape(old), rb"\g<1>" + new, data)


@asynccontextmanager
async def log_in(partner: str, port: int) -> AsyncIterator[asyncssh.SFTPClient]:
    async with (
        asyncssh.connect(
            "127.0.0.1",
            port,
            username=partner,
            client_keys=[str(ROOT / "keys" / partner)],
            known_hosts=str(ROOT / "keys" / "known_hosts"),
            config=None,
            agent_path=None,
        ) as connection,
        connection.start_sftp_client() as sftp,
    ):
        yield sftp


async def upload(sftp: asyncssh.SFTPClient, name: str, data: bytes) -> None:
    """Under a temporary name first, so the hub never reads half a file."""
    async with sftp.open(f"/inbox/{name}.tmp", "wb") as remote:
        await remote.write(data)
    await sftp.posix_rename(f"/inbox/{name}.tmp", f"/inbox/{name}")


async def send(partner: str, files: list[Path], new: bool) -> None:
    env = read_env(ROOT / ".env")
    start = datetime.now()
    async with log_in(partner, int(env["SFTP_PORT"])) as sftp:
        for number, path in enumerate(files):
            data = path.read_bytes()
            if new:
                data = with_new_reference(data, f"{start:%y%m%d%H%M%S}{number:02d}")
            name = f"{path.stem}-{start:%H%M%S}.edi"
            await upload(sftp, name, data)
            print(f"sent as {partner}: {name}")
    print(f"See it at http://localhost:{env['API_PORT']}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Send files to the hub as a partner.")
    parser.add_argument("files", nargs="+", type=Path)
    parser.add_argument("--partner", default="partner-a")
    parser.add_argument("--new", action="store_true", help="give each file a new control reference")
    options = parser.parse_args()
    if missing := [str(path) for path in options.files if not path.is_file()]:
        print(f"no such file: {', '.join(missing)}", file=sys.stderr)
        return 2
    if not (ROOT / "keys" / options.partner).exists():
        print(f"there is no key for {options.partner} in the keys folder", file=sys.stderr)
        return 2
    asyncio.run(send(options.partner, options.files, options.new))
    return 0


if __name__ == "__main__":
    sys.exit(main())
