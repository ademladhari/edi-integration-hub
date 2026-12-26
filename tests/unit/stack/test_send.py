"""`make send` must change the control reference and nothing else."""

from pathlib import Path

import send
from edi_core import parse

SAMPLES = Path(__file__).parents[2] / "samples"


def test_a_new_reference_leaves_the_rest_alone() -> None:
    data = (SAMPLES / "valid" / "messages" / "orders.edi").read_bytes()
    changed = send.with_new_reference(data, "26122613450000")
    assert parse(changed).header.value(5) == "26122613450000"
    assert changed.replace(b"26122613450000", b"ORD0001") == data


def test_a_file_without_a_header_is_sent_as_it_is() -> None:
    data = (SAMPLES / "invalid" / "envelope" / "interchange-header-missing.edi").read_bytes()
    assert send.with_new_reference(data, "X") == data
