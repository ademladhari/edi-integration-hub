"""Where does the processor spend its time? Runs the real one, with a stopwatch around each step.

    make load-profile       takes the processor's place for a minute, under a burst of traffic

Prints the average time per file, waiting included. Steps that belong to a bigger one are indented.
This file runs inside a container, so it only uses what is installed there.
"""

import asyncio
import functools
import inspect
import sys
import threading
import time
from collections import Counter, defaultdict
from collections.abc import Awaitable, Callable, Generator
from typing import Any

import asyncssh

from edi_mapping import PartnerMapping
from hub_common.settings import HubSettings
from hub_common.sftp import PartnerFiles
from hub_processor import __main__ as program
from hub_processor import analysis, service
from hub_processor.service import Processor

LOGIN = "       log in to the SFTP server"
STEPS: tuple[tuple[object, str, str], ...] = (
    (Processor, "process", "one file, all of it"),
    (Processor, "_check", "  1. check"),
    (analysis, "read_file", "       read the segments"),
    (service, "open_quantities", "       look up the orders"),
    (analysis, "judge", "       apply the rules"),
    (analysis, "answer", "       write the CONTRL"),
    (Processor, "_map", "  2. map"),
    (service, "load_mapping", "       read the mapping file"),
    (PartnerMapping, "apply", "       apply it"),
    (Processor, "_queue", "  3. queue"),
    (Processor, "_send_answer", "  4. answer"),
    (asyncssh, "connect", LOGIN),
    (PartnerFiles, "put_in_outbox", "       upload the CONTRL"),
)
seconds: defaultdict[str, float] = defaultdict(float)
calls: Counter[str] = Counter()
lock = threading.Lock()


def note(name: str, start: float) -> None:
    with lock:  # some steps run in threads
        seconds[name] += time.perf_counter() - start
        calls[name] += 1


class TimedLogin:
    """`asyncssh.connect` can be awaited or used with `async with`, so both are measured."""

    def __init__(self, real: Any) -> None:
        self._real = real

    def __await__(self) -> Generator[Any, Any, Any]:
        return self._wait(self._real).__await__()

    async def __aenter__(self) -> Any:
        return await self._wait(self._real.__aenter__())

    async def __aexit__(self, *error: object) -> Any:
        return await self._real.__aexit__(*error)

    async def _wait(self, real: Awaitable[Any]) -> Any:
        start = time.perf_counter()
        try:
            return await real
        finally:
            note(LOGIN, start)


def timed(name: str, real: Callable[..., Any]) -> Callable[..., Any]:
    if name == LOGIN:
        return lambda *args, **kwargs: TimedLogin(real(*args, **kwargs))
    if inspect.iscoroutinefunction(real):

        @functools.wraps(real)
        async def waiting(*args: Any, **kwargs: Any) -> Any:
            start = time.perf_counter()
            try:
                return await real(*args, **kwargs)
            finally:
                note(name, start)

        return waiting

    @functools.wraps(real)
    def plain(*args: Any, **kwargs: Any) -> Any:
        start = time.perf_counter()
        try:
            return real(*args, **kwargs)
        finally:
            note(name, start)

    return plain


async def main(length: float) -> None:
    settings = program.Settings()
    assert isinstance(settings, HubSettings)
    for owner, attribute, name in STEPS:
        setattr(owner, attribute, timed(name, getattr(owner, attribute)))
    work = asyncio.ensure_future(program.work(settings))
    await asyncio.sleep(5)  # the first files pay for the start
    seconds.clear()
    calls.clear()
    start, cpu = time.perf_counter(), time.process_time()
    await asyncio.sleep(length)
    took, cpu = time.perf_counter() - start, time.process_time() - cpu
    files = calls[STEPS[0][2]] or 1
    print(f"{files} files in {took:.0f} s with {settings.workers} workers")
    print(f"{cpu / took:.0%} of one CPU, {1000 * cpu / files:.0f} ms of it per file\n")
    print(f"{'':36}{'ms per file':>12}{'calls':>8}")
    for _, _, name in STEPS:
        print(f"{name:36}{1000 * seconds[name] / files:12.1f}{calls[name] / files:8.1f}")
    work.cancel()
    await asyncio.wait([work])


if __name__ == "__main__":
    asyncio.run(main(float(sys.argv[1]) if len(sys.argv) > 1 else 40))
