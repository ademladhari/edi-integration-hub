"""The archive of raw files. Nothing in it is ever changed or deleted by the hub."""

import os
import shutil
from pathlib import Path
from uuid import uuid4


class Archive:
    """Files stored under their own hash, so the same content is kept once per partner."""

    def __init__(self, root: Path) -> None:
        self._root = root

    def store(self, partner: str, sha256: str, data: bytes) -> str:
        """Write a file safely to disk, and return its path within the archive."""
        path = Path(partner) / sha256[:2] / f"{sha256}.edi"
        target = self._root / path
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            # A half-written file must never carry the final name, not even after a power cut.
            temporary = target.with_suffix(f".{uuid4().hex}.tmp")
            try:
                with temporary.open("wb") as file:
                    file.write(data)
                    file.flush()
                    os.fsync(file.fileno())
                temporary.replace(target)
            except OSError:  # on a full disk, every new try would leave one more of them
                temporary.unlink(missing_ok=True)
                raise
        return path.as_posix()

    def space(self) -> tuple[int, int]:
        """The size of the disk below the archive and what is free, in bytes."""
        usage = shutil.disk_usage(self._root)
        return usage.total, usage.free

    def read(self, path: str) -> bytes:
        return (self._root / path).read_bytes()
