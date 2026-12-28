"""The generated rules, compared with the official text and with the rest of the library."""

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

from edi_core import Directory, SyntaxErrorCode, load_directory
from edi_core.contrl import ACCEPTED, REJECTED
from edi_core.envelope import MANDATORY
from edi_core.errors import CONTRL_CODES
from edi_core.specs import Format, GroupItem

ROOT = Path(__file__).parents[3]
SOURCE = ROOT / "specs" / "source" / "d96a.zip"

# Typed by hand from TRSD.96A: status and number of each element, then its components.
HANDWRITTEN = {
    "BGM": """
        C C002 = C 1001 an..3, C 1131 an..3, C 3055 an..3, C 1000 an..35
        C 1004 an..35
        C 1225 an..3
        C 4343 an..3
    """,
    "DTM": """
        M C507 = M 2005 an..3, C 2380 an..35, C 2379 an..3
    """,
    "LIN": """
        C 1082 n..6
        C 1229 an..3
        C C212 = C 7140 an..35, C 7143 an..3, C 1131 an..3, C 3055 an..3
        C C829 = C 5495 an..3, C 1082 n..6
        C 1222 n..2
        C 7083 an..3
    """,
    "NAD": """
        M 3035 an..3
        C C082 = M 3039 an..35, C 1131 an..3, C 3055 an..3
        C C058 = M 3124 an..35, C 3124 an..35, C 3124 an..35, C 3124 an..35, C 3124 an..35
        C C080 = M 3036 an..35, C 3036 an..35, C 3036 an..35, C 3036 an..35, C 3036 an..35, \
C 3045 an..3
        C C059 = M 3042 an..35, C 3042 an..35, C 3042 an..35, C 3042 an..35
        C 3164 an..35
        C 3229 an..9
        C 3251 an..9
        C 3207 an..3
    """,
    "QTY": """
        M C186 = M 6063 an..3, M 6060 n..15, C 6411 an..3
    """,
}


def describe(directory: Directory, tag: str) -> list[str]:
    """A segment specification in the notation used above."""

    def value(mandatory: bool, ref: str, form: Format) -> str:
        dots = "" if form.fixed else ".."
        return f"{'M' if mandatory else 'C'} {ref} {form.kind}{dots}{form.length}"

    lines = []
    for element in directory.segments[tag].elements:
        parts = [value(part.mandatory, part.ref, part.format) for part in element.components]
        status = "M" if element.mandatory else "C"
        lines.append(
            f"{status} {element.ref} = {', '.join(parts)}"
            if element.composite
            else f"{status} {parts[0][2:]}"
        )
    return lines


@pytest.mark.parametrize("tag", HANDWRITTEN)
def test_segment_matches_the_official_text(tag: str, directory: Directory) -> None:
    expected = [line.strip() for line in HANDWRITTEN[tag].strip().splitlines()]
    assert describe(directory, tag) == expected


def test_order_structure_matches_the_official_table(directory: Directory) -> None:
    structure = directory.messages["ORDERS"].structure
    assert [item.tag for item in structure[:7]] == ["UNH", "BGM", "DTM", "PAI", "ALI", "IMD", "FTX"]
    lines = next(item for item in structure if isinstance(item, GroupItem) and item.number == 25)
    assert (lines.tag, lines.mandatory, lines.max) == ("LIN", False, 200_000)
    prices = next(item for item in lines.items if isinstance(item, GroupItem) and item.number == 28)
    assert [(item.tag, item.max) for item in prices.items] == [
        *(("PRI", 1), ("CUX", 1), ("APR", 1), ("RNG", 1), ("DTM", 5)),
    ]


def test_order_response_structure_stops_before_the_notes(directory: Directory) -> None:
    """After this table, the official file has notes, and one of them starts like a row."""
    structure = directory.messages["ORDRSP"].structure
    assert [item.tag for item in structure][-4:] == ["MOA", "CNT", "ALC", "UNT"]
    lines = next(item for item in structure if isinstance(item, GroupItem) and item.number == 26)
    assert (lines.tag, lines.mandatory, lines.max) == ("LIN", False, 200_000)
    assert [item.tag for item in lines.items[:7]] == [
        *("LIN", "PIA", "IMD", "MEA", "QTY", "PCD", "ALI"),
    ]


def test_code_lists_keep_leading_zeros_names_and_deletions(directory: Directory) -> None:
    assert directory.codes["1001"]["220"] == "Order"
    assert directory.codes["2379"]["102"] == "CCYYMMDD"
    assert directory.codes["6063"]["8"] == (
        "Inventory quantity at supplier's subject to inspection by customer"
    )
    assert "6411" not in directory.codes  # units come from UN/ECE Recommendation 20


def test_contrl_codes_exist_in_the_official_list(directory: Directory) -> None:
    assert {str(code) for code in SyntaxErrorCode} <= directory.codes["0085"].keys()
    assert set(CONTRL_CODES.values()) == set(SyntaxErrorCode)
    assert directory.codes["0083"][REJECTED] == "This level and all lower levels rejected"
    assert directory.codes["0083"][ACCEPTED].startswith("This level acknowledged")


def test_envelope_rules_match_the_official_service_segments(directory: Directory) -> None:
    for tag, rules in MANDATORY.items():
        official = [
            (number, position, part.ref)
            for number, element in enumerate(directory.segments[tag].elements, start=1)
            for position, part in enumerate(element.components, start=1)
            if element.mandatory and part.mandatory
        ]
        assert [(number, position, name[:4]) for number, position, name in rules] == official


def test_every_spec_file_names_its_source() -> None:
    files = sorted((ROOT / "specs" / "d96a").rglob("*.yaml"))
    assert len(files) == 9
    for path in files:
        assert path.read_text("utf-8").splitlines()[1].startswith("# Source: UN/EDIFACT directory")


def load_generator() -> ModuleType:
    path = ROOT / "tools" / "specgen" / "generate.py"
    spec = importlib.util.spec_from_file_location("specgen", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["specgen"] = module
    spec.loader.exec_module(module)
    return module


@pytest.mark.skipif(not SOURCE.exists(), reason="needs the UNECE zip in specs/source")
def test_generator_reproduces_the_committed_files() -> None:
    files = load_generator().generate(SOURCE)
    folder = ROOT / "specs" / "d96a"
    committed = {
        path.relative_to(folder).as_posix(): path.read_bytes() for path in folder.rglob("*.yaml")
    }
    assert {name: text.encode() for name, text in files.items()} == committed


def test_generator_refuses_another_file(tmp_path: Path) -> None:
    other = tmp_path / "d96a.zip"
    other.write_bytes(b"something else")
    generator = load_generator()
    with pytest.raises(generator.SourceError, match=r"not the D\.96A zip"):
        generator.generate(other)


def test_loading_needs_a_specs_folder_and_known_formats(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="not a format"):
        Format.from_text("x..3")
    with pytest.raises(FileNotFoundError):
        load_directory(tmp_path)
