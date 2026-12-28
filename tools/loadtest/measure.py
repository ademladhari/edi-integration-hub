"""Turns a finished run into numbers: throughput and latency per phase and per minute."""

import statistics
import time
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

import psycopg

from simulator import Phase, Sent

DELIVERED = """
    SELECT i.partner_id AS partner, i.source_name AS name,
           extract(epoch FROM i.received_at)::float8 AS received,
           extract(epoch FROM max(e.at))::float8 AS last, count(*) AS messages,
           array_agg(extract(epoch FROM e.at)::float8) AS moments
    FROM interchanges i
    JOIN messages m ON m.interchange_id = i.id
    JOIN message_events e ON e.message_id = m.id AND e.to_status = 'DELIVERED'
    WHERE i.direction = 'in' AND starts_with(i.control_reference, %s)
    GROUP BY i.id
"""


@dataclass(frozen=True, slots=True)
class Journey:
    """One delivered message."""

    sent: float
    """Seconds after the start of the run, when its file was complete on the server."""
    delivered: float

    @property
    def seconds(self) -> float:
        return self.delivered - self.sent


def clock_difference(connection: psycopg.Connection[dict[str, Any]]) -> float:
    """How far the containers' clock is ahead of ours, in seconds. From the fastest of 20 tries."""
    tries = []
    for _ in range(20):
        before = time.time()
        row = connection.execute(
            "SELECT extract(epoch FROM clock_timestamp())::float8 AS now"
        ).fetchone()
        after = time.time()
        assert row
        tries.append((after - before, row["now"] - (before + after) / 2))
    _, difference = min(tries)
    return float(difference)


def read_journeys(
    connection: psycopg.Connection[dict[str, Any]],
    run: str,
    sent: Iterable[Sent],
    start: float,
    ahead: float,
) -> list[Journey]:
    uploaded = {(one.file.partner, one.file.name): one.at - start for one in sent}
    journeys = []
    for row in connection.execute(DELIVERED, [run]):
        at = uploaded[row["partner"], row["name"]]
        journeys += [Journey(at, moment - ahead - start) for moment in row["moments"]]
    return journeys


def percentiles(values: list[float]) -> dict[str, float]:
    """p50, p95, p99 and the longest. Empty if there are too few values to say anything."""
    if len(values) < 100:
        return {}
    cuts = statistics.quantiles(values, n=100, method="inclusive")
    return {"p50": cuts[49], "p95": cuts[94], "p99": cuts[98], "max": max(values)}


def by_phase(journeys: list[Journey], phases: list[Phase]) -> list[dict[str, Any]]:
    """Latency of the messages that were sent in a phase, and deliveries while it lasted."""
    rows, start = [], 0.0
    for phase in phases:
        end = start + phase.seconds
        latencies = [one.seconds for one in journeys if start <= one.sent < end]
        deliveries = sum(start <= one.delivered < end for one in journeys)
        rows.append(
            {
                "phase": phase.name,
                "minutes": phase.seconds / 60,
                "sent_per_second": round(len(latencies) / phase.seconds, 1),
                "delivered_per_second": round(deliveries / phase.seconds, 1),
                **{name: round(value, 2) for name, value in percentiles(latencies).items()},
            }
        )
        start = end
    return rows


def by_minute(journeys: list[Journey]) -> list[dict[str, Any]]:
    sent: dict[int, list[float]] = defaultdict(list)
    delivered: dict[int, int] = defaultdict(int)
    for one in journeys:
        sent[int(one.sent // 60)].append(one.seconds)
        delivered[int(one.delivered // 60)] += 1
    rows = []
    for minute in range(max([*sent, *delivered], default=-1) + 1):
        latencies = percentiles(sent[minute])
        rows.append(
            {
                "minute": minute,
                "sent": len(sent[minute]),
                "delivered": delivered[minute],
                **{name: round(value, 2) for name, value in latencies.items()},
            }
        )
    return rows


def container_table(
    rows: list[Mapping[str, float]], start: float, end: float
) -> list[dict[str, Any]]:
    """Average and highest load of each container between two moments of the run."""
    inside = [row for row in rows if start <= row["seconds"] < end]
    names = dict.fromkeys(name for row in inside for name in row)
    services = [name.removesuffix("_cpu_percent") for name in names if "_cpu_" in name]
    table = []
    for service in services:
        loads = [row[f"{service}_cpu_percent"] for row in inside if f"{service}_cpu_percent" in row]
        memory = [row[f"{service}_memory_mb"] for row in inside if f"{service}_memory_mb" in row]
        table.append(
            {
                "service": service,
                "cpu_average": round(statistics.fmean(loads), 1),
                "cpu_highest": max(loads),
                "memory_highest_mb": max(memory),
            }
        )
    return sorted(table, key=lambda row: -row["cpu_average"])
