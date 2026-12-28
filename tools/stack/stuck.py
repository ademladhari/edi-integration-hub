"""Finds the messages that wait for a person, and hands them on again (all of them, or some).

An operator does this on the dashboard, after solving the cause. The tests and drills use this to
clean up behind themselves.
"""

from collections.abc import Collection, Mapping
from typing import Any

import httpx

from keys import ROOT, read_env

WAITING = (("DEAD", "in", "resend"), ("FAILED", "in", "reprocess"), ("FAILED", "out", "reprocess"))
REFUSED = ("REJECTED", "out", "reprocess")
AT_ONCE = 100


def connect(env: Mapping[str, str]) -> httpx.Client:
    return httpx.Client(
        base_url=f"http://127.0.0.1:{env['API_PORT']}",
        headers={"X-API-Key": env["API_KEY"]},
        timeout=30,
    )


def stuck(api: httpx.Client) -> dict[str, list[dict[str, Any]]]:
    """The messages by the action that they need: "resend" or "reprocess"."""
    found: dict[str, list[dict[str, Any]]] = {"resend": [], "reprocess": []}
    for status, direction, action in (*WAITING, REFUSED):
        query = {"status": status, "direction": direction, "limit": str(AT_ONCE)}
        answer = api.get("/api/messages", params=query)
        answer.raise_for_status()
        found[action] += answer.json()["items"]
    return found


def hand_on(api: httpx.Client, action: str, ids: Collection[str]) -> int:
    """Resend or reprocess these messages. Returns how many were taken."""
    if not ids:
        return 0
    answer = api.post(f"/api/messages/{action}", json={"ids": list(ids)})
    answer.raise_for_status()
    return len(answer.json()["done"])


def solve_all() -> int:
    """Hand on everything that is stuck, once each: what fails again needs a closer look."""
    tried: set[str] = set()
    with connect(read_env(ROOT / ".env")) as api:
        while True:
            new = {
                action: {item["id"] for item in items} - tried
                for action, items in stuck(api).items()
            }
            if not any(new.values()):
                return len(tried)
            for action, ids in new.items():
                hand_on(api, action, ids)
                tried |= ids


if __name__ == "__main__":
    print(f"handed on {solve_all()} messages")
