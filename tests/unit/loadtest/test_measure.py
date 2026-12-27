"""The arithmetic of the load test. A wrong number here would end up in the results."""

import random

from measure import Journey, by_minute, by_phase, container_table, percentiles
from sampler import CONTAINER, _general, read_size, write_csv
from simulator import Phase


def test_percentiles_of_a_known_series() -> None:
    values = [float(n) for n in range(1, 1002)]  # 1 to 1001: the middle is 501
    random.Random(1).shuffle(values)
    assert percentiles(values) == {"p50": 501, "p95": 951, "p99": 991, "max": 1001}


def test_too_few_values_say_nothing() -> None:
    assert percentiles([1.0] * 99) == {}


def test_a_message_belongs_to_the_phase_in_which_it_was_sent() -> None:
    phases = [Phase("steady", 100, 1), Phase("burst", 100, 3)]
    steady = [Journey(float(n % 100), n % 100 + 20.0) for n in range(200)]
    burst = [Journey(100 + n / 3, 100 + n / 3 + 50.0) for n in range(300)]
    first, second = by_phase([*burst, *steady], phases)
    assert (first["p50"], first["p99"], first["max"]) == (20.0, 20.0, 20.0)
    assert (second["p50"], second["max"]) == (50.0, 50.0)
    assert (first["sent_per_second"], second["sent_per_second"]) == (2.0, 3.0)
    assert first["delivered_per_second"] == 1.6, "the last ones arrive in the burst"
    assert second["delivered_per_second"] == 1.9, "the rest arrives after the end"


def test_minutes_without_messages_are_shown() -> None:
    rows = by_minute([Journey(5.0, 6.0)] * 100 + [Journey(125.0, 190.0)])
    assert [(row["minute"], row["sent"], row["delivered"]) for row in rows] == [
        (0, 100, 100),
        (1, 0, 0),
        (2, 1, 0),
        (3, 0, 1),
    ]
    assert rows[0]["p50"] == 1.0
    assert "p50" not in rows[2]


def test_sizes_from_docker() -> None:
    assert read_size("73.5MiB / 256MiB") == 73.5 * 2**20
    assert read_size("1.25GiB / 2GiB") == 1.25 * 2**30
    assert read_size("512KiB / 1GiB") == 512 * 2**10
    assert read_size("0B / 0B") == 0


def test_only_the_containers_of_the_stack_count() -> None:
    names = ["edi-hub-erp-mock-1", "edi-hub-processor-2", "other-processor-1", "edi-hub"]
    found = [match[1] for name in names if (match := CONTAINER.fullmatch(name))]
    assert found == ["erp-mock", "processor"]


def test_the_same_trouble_gives_the_same_text() -> None:
    lines = [
        "2026-12-26 15:28:50,797 WARNING hub_intake.service sim-01: can't read",
        "2026-12-26 15:28:59,226 WARNING hub_intake.service sim-10: can't read",
    ]
    text = "WARNING hub_intake.service <partner>: can't read"
    assert [_general(line) for line in lines] == [text, text]


def test_the_table_of_the_containers(tmp_path) -> None:  # type: ignore[no-untyped-def]
    rows = [
        {"seconds": 0.0, "api_cpu_percent": 90.0, "api_memory_mb": 500.0},
        {"seconds": 10.0, "api_cpu_percent": 10.0, "api_memory_mb": 50.0},
        {
            "seconds": 20.0,
            "api_cpu_percent": 20.0,
            "api_memory_mb": 60.0,
            "db_cpu_percent": 5.0,
            "db_memory_mb": 7.0,
        },
    ]
    assert container_table(list(rows), 5, 25) == [
        {"service": "api", "cpu_average": 15.0, "cpu_highest": 20.0, "memory_highest_mb": 60.0},
        {"service": "db", "cpu_average": 5.0, "cpu_highest": 5.0, "memory_highest_mb": 7.0},
    ]
    write_csv(rows, tmp_path / "x" / "samples.csv")
    text = (tmp_path / "x" / "samples.csv").read_text("utf-8").splitlines()
    assert text[0] == "seconds,api_cpu_percent,api_memory_mb,db_cpu_percent,db_memory_mb"
    assert text[1] == "0.0,90.0,500.0,,"
