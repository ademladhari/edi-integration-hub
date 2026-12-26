"""The demo traffic must be what it claims: valid files, with new numbers, and some broken ones."""

from pathlib import Path

from edi_core import load_directory, parse, validate
from traffic import LATER, File, Traffic

SPECS = Path(__file__).parents[3] / "specs"


def files(count: int, broken: float) -> list[File]:
    traffic = Traffic("26120000", broken)
    return [file for number in range(count) for file in traffic.trade(number)]


def test_without_broken_files_all_are_valid_and_new() -> None:
    directory = load_directory(SPECS)
    found = files(30, broken=0)
    assert {file.partner for file in found} == {"partner-a", "partner-b"}
    references = []
    for file in found:
        interchange = parse(file.data)
        assert validate(interchange, directory) == ()
        references.append(interchange.header.value(5))
    contents = {file.data for file in found}
    assert len(set(references)) == len(contents) == 30 + 2 * (30 - LATER)
    assert len(found) > len(contents), "some files should come twice"


def test_a_trade_keeps_its_order_number() -> None:
    texts = {file.data for file in files(LATER + 1, broken=0)}  # copies count once
    assert sum(b"PO-2026-1001-26120000-0" in text for text in texts) == 3


def test_the_share_of_broken_files() -> None:
    directory = load_directory(SPECS)
    assert all(validate(parse(file.data), directory) for file in files(5, broken=1))
