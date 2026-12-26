"""Checks on the workspace itself: packages install, and edi_core stays pure."""

import ast
import importlib
from importlib.resources import files
from pathlib import Path

import pytest

import edi_core

PACKAGES = [
    "edi_cli",
    "edi_core",
    "hub_api",
    "hub_common",
    "hub_delivery",
    "hub_erp_mock",
    "hub_intake",
    "hub_outbound",
    "hub_processor",
]

# The core library must stay usable anywhere: no network, database or processes.
FORBIDDEN_IN_CORE = {
    "aio_pika",
    "asyncio",
    "asyncssh",
    "fastapi",
    "http",
    "httpx",
    "psycopg",
    "requests",
    "socket",
    "sqlalchemy",
    "sqlite3",
    "subprocess",
    "urllib",
}


def imported_modules(source: str) -> set[str]:
    """Top-level names of every absolute import in the source, nested ones included."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            found.add(node.module.split(".")[0])
    return found


@pytest.mark.parametrize("name", PACKAGES)
def test_package_is_installed_and_typed(name: str) -> None:
    importlib.import_module(name)
    assert files(name).joinpath("py.typed").is_file()


def test_import_scan_sees_nested_and_dotted_imports() -> None:
    source = "import os.path\ndef f():\n    from urllib.request import urlopen\n"
    assert imported_modules(source) == {"os", "urllib"}


def test_edi_core_does_no_io() -> None:
    modules = sorted(Path(edi_core.__file__).parent.rglob("*.py"))
    assert modules
    offenders = {
        path.name: sorted(bad)
        for path in modules
        if (bad := imported_modules(path.read_text(encoding="utf-8")) & FORBIDDEN_IN_CORE)
    }
    assert offenders == {}
