"""Compares what the generator sent with what the hub and the ERP have. Nothing may be missing,
nothing may be there twice, and every message must have ended as expected.
"""

import json
import re
import urllib.request
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

import psycopg
from psycopg.rows import dict_row

from batches import File

ON_THE_WAY = ("RECEIVED", "VALIDATED", "MAPPED", "CREATED")
ERP_TYPES = {"ORDERS": "order", "DESADV": "despatch_advice", "INVOIC": "invoice"}

HUB = """
    SELECT i.partner_id AS partner, i.source_name AS name, i.control_reference AS reference,
           i.duplicate_of IS NOT NULL AS copy, m.position, m.status, m.message_type AS type,
           m.document_number AS number,
           ARRAY(SELECT issue ->> 'code' FROM jsonb_array_elements(m.issues) issue
                 WHERE issue ->> 'severity' = 'error') AS codes
    FROM interchanges i JOIN messages m ON m.interchange_id = i.id
    WHERE i.direction = 'in' AND starts_with(i.control_reference, %s)
    ORDER BY i.id, m.position
"""
RESPONSES = """
    SELECT m.order_number AS number, m.status
    FROM messages m JOIN messages o ON o.id = m.answers
    JOIN interchanges i ON i.id = o.interchange_id
    WHERE m.direction = 'out' AND starts_with(i.control_reference, %s)
"""


@dataclass(slots=True)
class Result:
    files: int = 0
    copies: int = 0
    accepted: int = 0
    rejected: int = 0
    in_erp: int = 0
    responses: int = 0
    confirmed: int = 0
    answers: int = 0
    problems: list[str] = field(default_factory=list)

    @property
    def fine(self) -> bool:
        return not self.problems


def compare(
    files: Iterable[File],
    hub: Iterable[Mapping[str, Any]],
    erp: Iterable[Mapping[str, Any]],
    responses: Iterable[Mapping[str, Any]],
    answers: Mapping[tuple[str, str], int] | None = None,
) -> Result:
    """`hub`, `erp` and `responses` hold everything that they know about this run. `answers` is
    how many CONTRL files each file got. None: nobody counted them."""
    result, sent = Result(), defaultdict[tuple[str, str], list[File]](list)
    for file in files:
        sent[file.partner, file.reference].append(file)
        result.files += 1
    found = defaultdict[tuple[str, str], dict[str, list[Mapping[str, Any]]]](
        lambda: defaultdict(list)
    )
    for row in hub:
        found[row["partner"], row["reference"]][row["name"]].append(row)
    wanted: Counter[tuple[str, str]] = Counter()
    orders = set()
    for key, same in sent.items():
        _compare_file(result, same, found.pop(key, {}))
        for message in same[0].messages:
            if not message.code:
                wanted[ERP_TYPES[message.kind], message.number] += 1
                result.accepted += 1
                if message.kind == "ORDERS":
                    orders.add(message.number)
            else:
                result.rejected += 1
        if answers is not None:
            count = answers.get(key, 0)
            result.answers += count
            if count != 1:
                result.problems.append(f"{same[0].name}: {count} CONTRL files instead of 1")
    result.problems += [f"{key[1]}: the hub has it, but it was never sent" for key in found]
    _compare_erp(result, wanted, erp)
    _compare_responses(result, orders, responses)
    return result


def _compare_file(
    result: Result, same: list[File], found: dict[str, list[Mapping[str, Any]]]
) -> None:
    """All uploads of one content. One of them counts, the others are duplicates."""
    originals = 0
    for file in same:
        rows = found.pop(file.name, [])
        if not rows:
            result.problems.append(f"{file.name}: lost, the hub doesn't have it")
        elif rows[0]["copy"]:
            result.copies += 1
            if [row["status"] for row in rows] != ["DUPLICATE"]:
                result.problems.append(f"{file.name}: a copy, but {rows[0]['status']}")
        else:
            originals += 1
            _compare_messages(result, file, rows)
    if originals > 1:
        result.problems.append(f"{same[0].name}: processed {originals} times")
    result.problems += [f"{name}: the hub has it, but it was never sent" for name in found]


def _compare_messages(result: Result, file: File, rows: list[Mapping[str, Any]]) -> None:
    if len(rows) != len(file.messages):
        result.problems.append(f"{file.name}: {len(rows)} messages, not {len(file.messages)}")
        return
    for expected, row in zip(file.messages, rows, strict=True):
        status = "REJECTED" if expected.code else "DELIVERED"
        codes = {expected.code} if expected.code else set()
        if row["status"] != status or set(row["codes"]) != codes:
            result.problems.append(
                f"{file.name}, {expected.number}: {row['status']} {sorted(set(row['codes']))},"
                f" expected {status} {sorted(codes)}"
            )
        elif not expected.code and row["number"] != expected.number:
            result.problems.append(f"{file.name}: {row['number']}, not {expected.number}")


def _compare_erp(
    result: Result, wanted: Counter[tuple[str, str]], erp: Iterable[Mapping[str, Any]]
) -> None:
    there = Counter({(row["type"], row["number"]): row["copies"] for row in erp})
    result.in_erp = there.total()
    for key in sorted(wanted.keys() | there.keys()):
        if there[key] != wanted[key]:
            result.problems.append(f"{key[1]}: {there[key]} times in the ERP, not {wanted[key]}")


def _compare_responses(
    result: Result, orders: set[str], responses: Iterable[Mapping[str, Any]]
) -> None:
    made: Counter[str] = Counter()
    for row in responses:
        made[row["number"]] += 1
        result.confirmed += row["status"] == "ACKNOWLEDGED"
    result.responses = made.total()
    for number in sorted(orders | made.keys()):
        if made[number] != (number in orders):
            result.problems.append(f"{number}: {made[number]} order responses")


# --- Reading the running stack --------------------------------------------------------------


def database(env: Mapping[str, str]) -> psycopg.Connection[dict[str, Any]]:
    return psycopg.connect(
        host="127.0.0.1",
        port=env["POSTGRES_PORT"],
        user=env["POSTGRES_USER"],
        password=env["POSTGRES_PASSWORD"],
        dbname=env["POSTGRES_DB"],
        row_factory=dict_row,
        autocommit=True,
    )


def unfinished(connection: psycopg.Connection[dict[str, Any]]) -> int:
    """Messages that are still on their way, in either direction."""
    query = "SELECT count(*) AS number FROM messages WHERE status = ANY(%s)"
    row = connection.execute(query, [list(ON_THE_WAY)]).fetchone()
    assert row
    return int(row["number"])


def read_hub(connection: psycopg.Connection[dict[str, Any]], run: str) -> list[dict[str, Any]]:
    return connection.execute(HUB, [run]).fetchall()


def read_responses(
    connection: psycopg.Connection[dict[str, Any]], run: str
) -> list[dict[str, Any]]:
    return connection.execute(RESPONSES, [run]).fetchall()


def read_erp(env: Mapping[str, str], run: str) -> list[dict[str, Any]]:
    assert re.fullmatch(r"[a-z0-9]+", run)
    url = f"http://127.0.0.1:{env['ERP_PORT']}/documents/numbers?part=-{run}-"
    with urllib.request.urlopen(url, timeout=120) as response:
        rows: list[dict[str, Any]] = json.load(response)
    return rows


def verify(
    env: Mapping[str, str],
    run: str,
    files: Iterable[File],
    answers: Mapping[tuple[str, str], int] | None = None,
) -> Result:
    with database(env) as connection:
        hub, responses = read_hub(connection, run), read_responses(connection, run)
    return compare(files, hub, read_erp(env, run), responses, answers)
