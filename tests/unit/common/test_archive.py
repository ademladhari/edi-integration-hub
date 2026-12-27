"""The archive on a disk that fails."""

import errno
import os
from pathlib import Path

import pytest

from hub_common.archive import Archive

HASH = "ab" * 32


def files(root: Path) -> list[Path]:
    return [path for path in root.rglob("*") if path.is_file()]


def test_a_full_disk_leaves_nothing_behind(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Intake tries every two seconds. Six minutes of a full disk once left 36,285 files."""

    def full(descriptor: int) -> None:
        raise OSError(errno.ENOSPC, "No space left on device")

    archive = Archive(tmp_path)
    with monkeypatch.context() as patch:
        patch.setattr(os, "fsync", full)
        with pytest.raises(OSError, match="No space left"):
            archive.store("partner-a", HASH, b"content")
    assert files(tmp_path) == []
    path = archive.store("partner-a", HASH, b"content")
    assert archive.read(path) == b"content"


def test_the_same_content_is_kept_once(tmp_path: Path) -> None:
    archive = Archive(tmp_path)
    assert archive.store("partner-a", HASH, b"x") == archive.store("partner-a", HASH, b"x")
    assert len(files(tmp_path)) == 1
