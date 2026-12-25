"""Shared by the core tests: the official D.96A directory, loaded once."""

from pathlib import Path

import pytest

from edi_core import Directory, load_directory

ROOT = Path(__file__).parents[3]


@pytest.fixture(scope="session")
def directory() -> Directory:
    return load_directory(ROOT / "specs" / "d96a")
