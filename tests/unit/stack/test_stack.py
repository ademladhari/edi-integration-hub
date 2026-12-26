"""The local stack's files: safe defaults in Docker Compose, and keys that stay put."""

import os
import re
from pathlib import Path
from typing import Any

import asyncssh
import pytest
import yaml

import keys

ROOT = Path(__file__).parents[3]


@pytest.fixture(scope="module")
def services() -> dict[str, Any]:
    text = (ROOT / "ops" / "docker-compose.yml").read_text("utf-8")
    found: dict[str, Any] = yaml.safe_load(text)["services"]
    return found


# --- Docker Compose -------------------------------------------------------------------------


def test_every_container_is_checked_limited_and_pinned(services: dict[str, Any]) -> None:
    for name, service in services.items():
        assert service["healthcheck"]["test"], name
        assert service["mem_limit"], name
        assert "build" in service or re.search(r":v?\d+\.\d+", service["image"]), name


def test_ports_are_open_to_this_computer_only(services: dict[str, Any]) -> None:
    for name, service in services.items():
        for port in service.get("ports", []):
            assert port.startswith("127.0.0.1:"), f"{name} opens {port}"


def test_the_example_settings_cover_every_variable() -> None:
    text = (ROOT / "ops" / "docker-compose.yml").read_text("utf-8")
    used = set(re.findall(r"(?<!\$)\$\{(\w+)", text))
    settings = keys.read_env(ROOT / ".env.example")
    assert used == set(settings)
    for name, value in settings.items():
        assert (value == keys.PLACEHOLDER) == name.endswith(("PASSWORD", "KEY"))


# --- Keys and passwords ---------------------------------------------------------------------


@pytest.fixture
def project(tmp_path: Path) -> Path:
    example = (ROOT / ".env.example").read_text("utf-8")
    (tmp_path / ".env.example").write_text(example, "utf-8")
    return tmp_path


def test_passwords_are_generated_once(project: Path) -> None:
    first = keys.create_env(project)
    passwords = [value for name, value in first.items() if name.endswith(("PASSWORD", "KEY"))]
    assert len(passwords) == len(set(passwords)) == 5
    assert all(re.fullmatch(r"[0-9a-f]{32}", password) for password in passwords)
    assert keys.create_env(project) == first


def test_an_older_env_file_only_gets_what_it_lacks(project: Path) -> None:
    (project / ".env").write_text("POSTGRES_USER=mine\nPOSTGRES_PASSWORD=mine-too\n", "utf-8")
    settings = keys.create_env(project)
    assert set(settings) == set(keys.read_env(ROOT / ".env.example"))
    assert (settings["POSTGRES_USER"], settings["POSTGRES_PASSWORD"]) == ("mine", "mine-too")
    assert re.fullmatch(r"[0-9a-f]{32}", settings["GRAFANA_PASSWORD"])
    assert keys.create_env(project) == settings


def test_keys_are_created_once_and_fit_together(tmp_path: Path) -> None:
    keys.create_keys(tmp_path, ["partner-a", "partner-b"])
    before = {path: path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()}
    keys.create_keys(tmp_path, ["partner-a", "partner-b"])
    assert before == {path: path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()}
    for name in ("hub", "partner-a", "partner-b"):
        private = asyncssh.read_private_key(tmp_path / name)
        public = asyncssh.read_public_key(tmp_path / "sftp-server" / f"{name}.pub")
        assert private.convert_to_public() == public


def test_a_new_partner_gets_a_key_without_touching_the_others(tmp_path: Path) -> None:
    keys.create_keys(tmp_path, ["partner-a"])
    old = (tmp_path / "partner-a").read_bytes()
    keys.create_keys(tmp_path, ["partner-a", "partner-z"])
    assert (tmp_path / "partner-a").read_bytes() == old
    assert (tmp_path / "partner-z").exists()


def test_the_server_folder_holds_no_private_key_of_others(tmp_path: Path) -> None:
    keys.create_keys(tmp_path, ["partner-a"])
    assert {path.name for path in (tmp_path / "sftp-server").iterdir()} == {
        *("hub.pub", "partner-a.pub", "ssh_host_ed25519_key"),
    }


@pytest.mark.skipif(os.name == "nt", reason="Windows has no such file permissions")
def test_private_keys_are_readable_by_their_owner_only(tmp_path: Path) -> None:
    keys.create_keys(tmp_path, ["partner-a"])
    assert (tmp_path / "partner-a").stat().st_mode & 0o777 == 0o600
