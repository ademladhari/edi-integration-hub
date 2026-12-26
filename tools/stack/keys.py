"""Creates everything secret that the local stack needs: SSH keys and passwords (`make keys`).

Existing files are never replaced, so running it again is safe. To start over, delete .env and
the keys folder, then run `make down` and `make up`.
"""

import re
import secrets
from pathlib import Path

import asyncssh

ROOT = Path(__file__).resolve().parents[2]
PLACEHOLDER = "<generated>"


def main() -> None:
    settings = create_env(ROOT)
    create_keys(ROOT / "keys", settings["SFTP_PARTNERS"].split())


def create_env(root: Path) -> dict[str, str]:
    """Copy .env.example to .env with fresh passwords. Return its settings.

    An existing .env keeps its values, and only gets the settings that it doesn't have yet.
    """
    path = root / ".env"
    example = (root / ".env.example").read_text("utf-8")
    if path.exists():
        existing = read_env(path)
        missing = {n: v for n, v in read_env(root / ".env.example").items() if n not in existing}
        if missing:
            lines = "".join(f"{name}={value}\n" for name, value in missing.items())
            with path.open("a", encoding="utf-8", newline="\n") as file:
                file.write("\n# Added by a newer version\n" + _fill_in(lines))
        print(f"kept     .env{', added ' + ', '.join(missing) if missing else ''}")
    else:
        path.write_text(_fill_in(example), encoding="utf-8", newline="\n")
        path.chmod(0o600)
        print("created  .env")
    return read_env(path)


def _fill_in(text: str) -> str:
    """Replace each placeholder with a password of its own."""
    return re.sub(re.escape(PLACEHOLDER) + "$", _password, text, flags=re.MULTILINE)


def read_env(path: Path) -> dict[str, str]:
    """The settings in a .env file."""
    lines = (line.strip() for line in path.read_text("utf-8").splitlines())
    pairs = (line.split("=", 1) for line in lines if line and not line.startswith("#"))
    return {name.strip(): value.strip() for name, value in pairs}


def create_keys(folder: Path, partners: list[str]) -> None:
    """One key pair per partner, one for the hub, and the server's own.

    Only the sftp-server folder is shared with the SFTP container. It holds no private key
    except the server's.
    """
    server = folder / "sftp-server"
    server.mkdir(parents=True, exist_ok=True)
    for name in ["hub", *partners]:
        private = folder / name
        public = _create_pair(private, name)
        (server / f"{name}.pub").write_bytes(public)
    host_key = _create_pair(server / "ssh_host_ed25519_key", "sftp-server")
    # Clients check the server against this file, so nobody can pose as it.
    (folder / "known_hosts").write_bytes(b"* " + host_key)


def _create_pair(path: Path, comment: str) -> bytes:
    """Create a key unless it exists. Return the public part."""
    if path.exists():
        print(f"kept     {path.name}")
        return asyncssh.read_private_key(path).export_public_key()
    key = asyncssh.generate_private_key("ssh-ed25519", comment=comment)
    key.write_private_key(path)
    path.chmod(0o600)
    print(f"created  {path.name}")
    return key.export_public_key()


def _password(_: re.Match[str]) -> str:
    return secrets.token_hex(16)  # letters and digits only, so it is safe in any URL


if __name__ == "__main__":
    main()
