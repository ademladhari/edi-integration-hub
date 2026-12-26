"""Mappings: the expected JSON for every sample, and what happens when something is missing."""

import json
import shutil
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from edi_core import Directory, load_directory, parse
from edi_mapping import Document, MappingError, Selector, SelectorError, load_mapping
from edi_mapping.schemas import schemas

ROOT = Path(__file__).parents[3]
PARTNERS = ROOT / "mappings" / "partners"
SAMPLES = ROOT / "tests" / "samples"
GOLDEN = ROOT / "tests" / "golden"
TYPES = ["orders", "desadv", "invoic"]


@pytest.fixture(scope="module")
def directory() -> Directory:
    return load_directory(ROOT / "specs")


def sample(partner: str, name: str) -> bytes:
    folder = "valid/messages" if partner == "partner-a" else f"partners/{partner}"
    return (SAMPLES / folder / f"{name}.edi").read_bytes()


def apply(folder: Path, data: bytes, directory: Directory) -> Document:
    message = parse(data).messages[0]
    return load_mapping(folder, message.header.value(2)).apply(message, directory)


def as_json(document: Document) -> str:
    return document.model_dump_json(indent=2, exclude_none=True) + "\n"


# --- Whole documents ------------------------------------------------------------------------


@pytest.mark.parametrize("name", TYPES)
@pytest.mark.parametrize("partner", ["partner-a", "partner-b"])
def test_samples_become_the_expected_json(partner: str, name: str, directory: Directory) -> None:
    document = apply(PARTNERS / partner, sample(partner, name), directory)
    assert as_json(document) == (GOLDEN / partner / f"{name}.json").read_text("utf-8")


@pytest.mark.parametrize("name", TYPES)
def test_the_json_fits_the_published_schema(name: str, directory: Directory) -> None:
    text = (GOLDEN / "partner-a" / f"{name}.json").read_text("utf-8")
    content = json.loads(text)
    schema = json.loads(schemas()[f"{content['document_type']}.schema.json"])
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate(content)


def test_the_published_schemas_are_up_to_date() -> None:
    published = {p.name: p.read_text("utf-8") for p in (ROOT / "docs" / "schemas").iterdir()}
    assert published == schemas(), "run `make schemas`"


def test_partners_a_and_b_differ_for_the_same_message_type(directory: Directory) -> None:
    with pytest.raises(MappingError):
        apply(PARTNERS / "partner-b", sample("partner-a", "orders"), directory)
    with pytest.raises(MappingError):
        apply(PARTNERS / "partner-a", sample("partner-b", "orders"), directory)


def test_a_new_partner_needs_only_a_folder(tmp_path: Path, directory: Directory) -> None:
    folder = tmp_path / "partner-c"
    shutil.copytree(SAMPLES / "partners" / "partner-c" / "mapping", folder)
    document = apply(folder, sample("partner-c", "orders"), directory)
    assert as_json(document) == (GOLDEN / "partner-c" / "orders.json").read_text("utf-8")


# --- Messages that lack something -----------------------------------------------------------


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        (
            b"LIN+2++9522000010021:EN'",
            b"LIN+2++9522000010038:EN'",
            "field lines[2].sku: '9522000010038' is not in products.csv"
            " (selector: LIN[3.2=EN] 3.1)",
        ),
        (
            b"LIN+2++9522000010021:EN'",
            b"LIN+2'",
            "field lines[2].sku: the message has no value for it (selector: LIN[3.2=EN] 3.1)",
        ),
        (
            b"QTY+21:120:PCE'",
            b"QTY+21:120:KGM'",
            "field lines[2].unit: 'KGM' is not in units.csv (selector: QTY[21] 1.3)",
        ),
        (
            b"QTY+21:120:PCE'",
            b"QTY+21:0:PCE'",
            "field lines[2].quantity: input should be greater than 0, but it is '0'"
            " (selector: QTY[21] 1.2)",
        ),
        (
            b"QTY+21:120:PCE'",
            b"QTY+21:many:PCE'",
            "field lines[2].quantity: 'many' is not a number (selector: QTY[21] 1.2)",
        ),
        (
            b"DTM+137:20261225:102'",
            b"DTM+137:2026-12-25:102'",
            "field issued: '2026-12-25' is not a date in format 102 (selector: DTM[137] 1.2)",
        ),
        (
            b"DTM+137:20261225:102'",
            b"DTM+137:20261225'",
            "field issued: '20261225' is not a date in format (none given)"
            " (selector: DTM[137] 1.2)",
        ),
        (
            b"NAD+SU+9522000000022::9++",
            b"NAD+SU+++",
            "field supplier.gln: the message has no value for it (selector: NAD 2)",
        ),
        (
            b"NAD+SU+",
            b"NAD+SE+",
            "field supplier: the message has no value for it (selector: NAD[SU])",
        ),
        (
            b"CUX+2:EUR:9'",
            b"CUX+2:euro:9'",
            "field currency: string should match pattern '^[A-Z]{3}$', but it is 'euro'"
            " (selector: CUX[2] 1.2)",
        ),
    ],
)
def test_errors_name_partner_type_field_and_selector(
    old: bytes, new: bytes, expected: str, directory: Directory
) -> None:
    data = sample("partner-a", "orders")
    assert old in data
    with pytest.raises(MappingError) as caught:
        apply(PARTNERS / "partner-a", data.replace(old, new), directory)
    assert str(caught.value) == f"partner-a ORDERS, {expected}"


def test_values_of_the_header_are_never_taken_from_a_line(directory: Directory) -> None:
    data = sample("partner-a", "orders").replace(b"DTM+2:20270104:102'\n", b"")
    data = data.replace(b"QTY+21:500:PCE'", b"QTY+21:500:PCE'\nDTM+2:20270202:102'")
    document = apply(PARTNERS / "partner-a", data, directory)
    assert "requested_delivery" not in document.model_dump(exclude_none=True)


def test_a_date_with_a_time_becomes_a_date(directory: Directory) -> None:
    document = apply(PARTNERS / "partner-a", sample("partner-a", "desadv"), directory)
    assert document.issued.isoformat() == "2027-01-03"  # sent as 202701031600


# --- Mistakes in a mapping file -------------------------------------------------------------


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        ("number: BGM 2", "nummer: BGM 2", "field nummer: Order has no such field"),
        ("  number: BGM 2\n", "", "field number: the mapping leaves it out, but it is required"),
        ("BGM 2", "BGM", "needs a segment, a space and a place"),
        ("BGM 2", "BG 2", "'BG' isn't a segment"),
        ("BGM 2", "BGM 0", "'0' in 'BGM 0' isn't a place"),
        ("BGM 2", "{select: BGM 2, as: money}", "'as' must be one of text, decimal, date"),
        ("BGM 2", "{selekt: BGM 2}", "only select, as, default and lookup are allowed"),
        ("BGM 2", "{as: text}", "it needs a selector or a default"),
        ("each: LIN", "all: LIN", "field lines: it needs 'group' or 'each', and 'fields'"),
        ("each: LIN", "each: lin", "field lines: 'lin' isn't a segment"),
        ("lookup: products.csv", "lookup: gone.csv", "the table gone.csv is missing or empty"),
        ("lookup: products.csv", "lookup: twice.csv", "twice.csv has the same code twice"),
        ("lookup: products.csv", "lookup: hole.csv", "every row of hole.csv needs two values"),
        ("lookup: products.csv", "lookup: empty.csv", "the table empty.csv is missing or empty"),
        ("fields:\n  number", "felder:\n  number", "must contain 'fields:' and nothing else"),
        ("  number: BGM 2", "  number: [BGM", "is not valid YAML"),
    ],
)
def test_mistakes_in_a_mapping_are_found_when_it_is_read(
    tmp_path: Path, old: str, new: str, expected: str
) -> None:
    folder = tmp_path / "partner-a"
    shutil.copytree(PARTNERS / "partner-a", folder)
    (folder / "twice.csv").write_text("a,b\n1,x\n1,y\n")
    (folder / "hole.csv").write_text("a,b\n1,\n")
    (folder / "empty.csv").write_text("")
    text = (folder / "orders.yaml").read_text("utf-8")
    assert old in text
    (folder / "orders.yaml").write_text(text.replace(old, new, 1), encoding="utf-8")
    with pytest.raises(MappingError) as caught:
        load_mapping(folder, "ORDERS")
    assert str(caught.value).startswith("partner-a ORDERS")
    assert expected in str(caught.value)


def test_a_missing_mapping_and_an_unknown_type(tmp_path: Path) -> None:
    with pytest.raises(MappingError, match=r"there is no mapping, orders\.yaml is missing"):
        load_mapping(tmp_path, "ORDERS")
    with pytest.raises(MappingError, match="no canonical document for this message type"):
        load_mapping(tmp_path, "PRICAT")


def test_every_mapping_in_the_repository_can_be_read() -> None:
    files = [p for p in PARTNERS.glob("*/*.yaml") if p.stem in TYPES]
    assert len(files) >= 6
    for file in files:
        load_mapping(file.parent, file.stem.upper())


# --- Selectors ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text", ["", "BGM", "BGM  ", "BGM[1 2", "BGM 1.2.3", "/BGM 2", "BGM[x=1] 2"]
)
def test_nonsense_is_not_a_selector(text: str) -> None:
    with pytest.raises(SelectorError):
        Selector.read(text)
