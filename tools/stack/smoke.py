"""Checks that every part of the running stack really works (`make smoke`)."""

import asyncio
import base64
import json
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any

import asyncssh
import psycopg

from keys import ROOT, read_env

HOST = "127.0.0.1"


def main() -> int:
    env = read_env(ROOT / ".env")
    checks: dict[str, Callable[[dict[str, str]], str]] = {
        "PostgreSQL": check_postgres,
        "RabbitMQ": check_rabbitmq,
        "SFTP": check_sftp,
        "Prometheus": check_prometheus,
        "Grafana": check_grafana,
        "Alert email": check_alert_email,
        "Hub API": check_api,
    }
    failed = 0
    for name, check in checks.items():
        started = time.monotonic()
        try:
            result = check(env)
            mark = "ok  "
        except Exception as error:  # whatever goes wrong, the other checks should still run
            result = f"{type(error).__name__}: {error}"
            mark = "FAIL"
            failed += 1
        print(f"{mark}  {name:<12} {result} ({time.monotonic() - started:.1f} s)", flush=True)
    print("everything works" if not failed else f"{failed} of {len(checks)} checks failed")
    return 1 if failed else 0


def check_postgres(env: dict[str, str]) -> str:
    with psycopg.connect(
        host=HOST,
        port=int(env["POSTGRES_PORT"]),
        user=env["POSTGRES_USER"],
        password=env["POSTGRES_PASSWORD"],
        dbname=env["POSTGRES_DB"],
        connect_timeout=5,
    ) as connection:
        row = connection.execute("SELECT current_setting('server_version')").fetchone()
    assert row is not None
    return f"answers a query, version {row[0]}"


def check_rabbitmq(env: dict[str, str]) -> str:
    overview = _get_json(
        env["RABBITMQ_UI_PORT"], "/api/overview", env["RABBITMQ_USER"], env["RABBITMQ_PASSWORD"]
    )
    return f"API answers, version {overview['rabbitmq_version']}"


def check_sftp(env: dict[str, str]) -> str:
    partners = env["SFTP_PARTNERS"].split()
    asyncio.run(_use_sftp(int(env["SFTP_PORT"]), partners))
    return f"{', '.join(partners)} can log in, upload and rename; the hub can collect"


async def _use_sftp(port: int, partners: list[str]) -> None:
    """Do what partners and the hub do: upload as .tmp, rename, fetch, move away.

    The name doesn't end in .edi, or the intake service would take the file as a real one.
    """
    for partner in partners:
        name = "smoke-test"
        async with _connect(port, partner, key=partner) as client:
            await client.makedirs("/inbox", exist_ok=True)
            async with client.open(f"/inbox/{name}.tmp", "wb") as file:
                await file.write(b"hello")
            await client.posix_rename(f"/inbox/{name}.tmp", f"/inbox/{name}.done")
            if sorted(await client.listdir("/")) != [".", "..", "inbox", "outbox"]:
                raise RuntimeError(f"{partner} sees more than its own folders")
        async with _connect(port, partner, key="hub") as client:
            async with client.open(f"/inbox/{name}.done", "rb") as file:
                content: object = await file.read()  # bytes, though its type says str
                if content != b"hello":
                    raise RuntimeError("the hub read something else than was uploaded")
            await client.posix_rename(f"/inbox/{name}.done", f"/inbox/processed/{name}.done")
            await client.remove(f"/inbox/processed/{name}.done")
    try:
        async with _connect(port, partners[0], key=partners[1]):
            pass
    except asyncssh.PermissionDenied:
        return
    raise RuntimeError(f"{partners[1]}'s key opens the account of {partners[0]}")


class _connect:
    """An SFTP session, as `async with _connect(...) as client`."""

    def __init__(self, port: int, user: str, key: str) -> None:
        self._options: dict[str, Any] = {
            "host": HOST,
            "port": port,
            "username": user,
            "client_keys": [str(ROOT / "keys" / key)],
            "known_hosts": str(ROOT / "keys" / "known_hosts"),
            "config": None,
            "agent_path": None,
        }

    async def __aenter__(self) -> asyncssh.SFTPClient:
        self._connection = await asyncio.wait_for(asyncssh.connect(**self._options), 10)
        return await self._connection.start_sftp_client()

    async def __aexit__(self, *_: object) -> None:
        self._connection.close()
        await self._connection.wait_closed()


def check_prometheus(env: dict[str, str]) -> str:
    """Wait until every target has been scraped once: right after start-up, some have not."""
    targets: list[dict[str, Any]] = []
    for _ in range(15):
        answer = _get_json(env["PROMETHEUS_PORT"], "/api/v1/targets?state=active")
        targets = answer["data"]["activeTargets"]
        if targets and all(target["health"] == "up" for target in targets):
            return f"collects metrics from {', '.join(sorted(t['labels']['job'] for t in targets))}"
        time.sleep(2)
    down = [f"{t['labels']['job']} ({t['lastError']})" for t in targets if t["health"] != "up"]
    raise RuntimeError(f"no metrics from {', '.join(down) or 'any target'}")


def check_grafana(env: dict[str, str]) -> str:
    path = "/api/datasources/uid/prometheus/health"
    health = _get_json(env["GRAFANA_PORT"], path, env["GRAFANA_USER"], env["GRAFANA_PASSWORD"])
    if health["status"] != "OK":
        raise RuntimeError(health["message"])
    return "login works and it reaches Prometheus"


def check_alert_email(env: dict[str, str]) -> str:
    """Raise a test alert and wait for its email."""
    name = f"SmokeTest{int(time.time())}"
    alert = {"labels": {"alertname": name}, "annotations": {"summary": "make smoke"}}
    _post_alert(env, alert)
    try:
        for _ in range(45):  # Alertmanager waits 30 s to group alerts that belong together
            mails = _get_json(env["MAILPIT_PORT"], "/api/v1/messages")["messages"]
            if any(name in mail["Subject"] for mail in mails):
                return "a test alert arrives in the Mailpit inbox"
            time.sleep(1)
    finally:
        _post_alert(env, alert | {"endsAt": "2020-01-01T00:00:00Z"})  # it is over
    raise RuntimeError("the test alert never reached Mailpit")


def _post_alert(env: dict[str, str], alert: dict[str, Any]) -> None:
    request = urllib.request.Request(
        f"http://{HOST}:{env['ALERTMANAGER_PORT']}/api/v2/alerts",
        json.dumps([alert]).encode(),
        {"Content-Type": "application/json"},
    )
    urllib.request.urlopen(request, timeout=5).close()


def _get_json(port: str, path: str, user: str = "", password: str = "") -> Any:
    request = urllib.request.Request(f"http://{HOST}:{port}{path}")
    if user:
        token = base64.b64encode(f"{user}:{password}".encode()).decode()
        request.add_header("Authorization", f"Basic {token}")
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.load(response)


def check_api(env: dict[str, str]) -> str:
    """Asks through the API what intake has written to the database."""
    request = urllib.request.Request(
        f"http://{HOST}:{env['API_PORT']}/api/partners", headers={"X-API-Key": env["API_KEY"]}
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        partners = [partner["id"] for partner in json.load(response) if partner["active"]]
    if not partners:
        raise RuntimeError("the hub knows no partners, is intake running?")
    return f"knows {', '.join(partners)}"


if __name__ == "__main__":
    sys.exit(main())
