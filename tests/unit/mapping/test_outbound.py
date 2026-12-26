"""Order responses: what each partner gets, and what happens when a template is wrong."""

import json
import re
import shutil
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pytest
from pydifact.segmentcollection import Interchange as PydifactInterchange

from edi_core import (
    DEFAULT_RULES,
    Directory,
    check_business_rules,
    load_directory,
    parse,
    read_header,
    validate,
)
from edi_mapping import MappingError, OrderResponse, load_mapping, load_outbound_mapping
from hub_erp_mock.answers import Decision, answer_order
from hub_outbound.compose import InvalidOutput, compose

ROOT = Path(__file__).parents[3]
PARTNERS = ROOT / "mappings" / "partners"
GOLDEN = ROOT / "tests" / "golden"
ORDERS = {
    "partner-a": ROOT / "tests/samples/valid/messages/orders.edi",
    "partner-b": ROOT / "tests/samples/partners/partner-b/orders.edi",
}
NOW = datetime(2026, 12, 26, 9, 30)
DECISIONS: list[Decision] = ["accepted", "changed", "rejected"]


@pytest.fixture(scope="module")
def directory() -> Directory:
    return load_directory(ROOT / "specs")


def response(partner: str, decision: Decision = "accepted", **changes: Any) -> dict[str, Any]:
    order = json.loads((GOLDEN / partner / "orders.json").read_text("utf-8"))
    return answer_order(order, decision, NOW.date()) | changes


def make(
    partner: str, document: dict[str, Any], directory: Directory, folder: Path | None = None
) -> bytes:
    header = read_header(ORDERS[partner].read_bytes())
    assert header is not None
    mapping = load_outbound_mapping(folder or PARTNERS / partner)
    return compose(document, header, mapping, directory, DEFAULT_RULES, "H00000007", NOW).content


# --- Whole files ----------------------------------------------------------------------------


@pytest.mark.parametrize("decision", DECISIONS)
@pytest.mark.parametrize("partner", ["partner-a", "partner-b"])
def test_each_partner_gets_the_expected_file(
    partner: str, decision: Decision, directory: Directory
) -> None:
    data = make(partner, response(partner, decision), directory)
    expected = (GOLDEN / partner / f"ordrsp-{decision}.edi").read_bytes()
    assert data == expected.replace(b"\r", b"").replace(b"\n", b"")


# pydifact has no rules for the service segments of syntax version 3, and says so.
@pytest.mark.filterwarnings("ignore::pydifact.exceptions.MissingImplementationWarning")
@pytest.mark.parametrize("path", sorted(GOLDEN.glob("*/ordrsp-*.edi")), ids=lambda p: p.stem)
def test_the_files_are_valid_and_another_library_reads_the_same(
    path: Path, directory: Directory
) -> None:
    """pydifact doesn't check any rules of the message, so that part rests on our validator."""
    data = path.read_bytes()
    file = parse(data)
    assert validate(file, directory) == ()
    assert check_business_rules(file, directory, DEFAULT_RULES, date(2026, 12, 26), {}) == ()
    seen = PydifactInterchange.from_str(data.decode("latin-1").replace("\r\n", "\n"))
    (message,) = seen.get_messages()
    assert (message.type, seen.control_reference) == ("ORDRSP", "H00000007")
    ours = [(one.tag, [list(e.components) for e in one.elements]) for one in file.messages[0].body]
    theirs = [
        (one.tag, [[e] if isinstance(e, str) else list(e) for e in one.elements])
        for one in message.segments
    ]
    assert ours == theirs


def test_the_answer_goes_back_to_the_sender(directory: Directory) -> None:
    ours = parse(make("partner-a", response("partner-a"), directory)).header
    theirs = parse(ORDERS["partner-a"].read_bytes()).header
    assert (ours.value(2), ours.value(3)) == (theirs.value(3), theirs.value(2))


# --- Values ---------------------------------------------------------------------------------


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    made = tmp_path / "partner-a"
    shutil.copytree(PARTNERS / "partner-a", made)
    return made


def segments(folder: Path, *lines: str, tables: str = "", **changes: Any) -> list[str]:
    """What a template with these lines makes."""
    text = "".join(f"  - {json.dumps(line)}\n" for line in lines)
    (folder / "ordrsp.yaml").write_text(f"segments:\n{text}{tables}", "utf-8")
    document = OrderResponse.model_validate(response("partner-a", **changes))
    return [
        "+".join([made.tag, *(":".join(e.components) for e in made.elements)])
        for made in load_outbound_mapping(folder).apply(document)
    ]


def test_values_are_written_as_edifact_wants_them(folder: Path) -> None:
    assert segments(folder, "DTM+137:{issued|date}:102") == ["DTM+137:20261226:102"]
    assert segments(folder, "CNT+2:{lines|count}") == ["CNT+2:2"]
    assert segments(folder, "RFF+ON:A{order_number}") == ["RFF+ON:APO-2026-1001"]
    assert segments(folder, "FTX+ACD+++{reason|optional}") == []
    table = "tables: {t: {accepted: 29}}\n"
    assert segments(folder, "BGM+231++{decision|t}", tables=table) == ["BGM+231++29"]


def test_a_separator_in_a_value_or_in_the_template_is_no_separator(folder: Path) -> None:
    made = segments(folder, "FTX+ZZZ+++a?+b?:c {reason}", reason="5+5: 'fine'?")
    assert made == ["FTX+ZZZ+++a+b:c 5+5: 'fine'?"]


def test_a_long_text_is_split_into_parts_that_fit(folder: Path) -> None:
    (made,) = segments(folder, "FTX+ACD+++{reason|text}", reason="x" * 100 + "\n" + "y" * 400)
    parts = made.removeprefix("FTX+ACD+++").split(":")
    assert [len(part) for part in parts] == [70] * 5
    assert "".join(parts).startswith("x" * 100 + " y")


def test_a_large_or_small_number_has_no_exponent(directory: Directory) -> None:
    document = response("partner-a")
    document["lines"][0] |= {"confirmed": "1E+3", "unit_price": "0.0000001"}
    data = make("partner-a", document, directory)
    assert b"QTY+113:1000:" in data
    assert b"PRI+AAA:0.0000001'" in data


@pytest.mark.parametrize("partner", ["partner-a", "partner-b"])
def test_the_partners_own_codes_come_back(partner: str, directory: Directory) -> None:
    """What we read out of their order must be written the same way in our answer."""
    order = parse(ORDERS[partner].read_bytes()).messages[0]
    document = load_mapping(PARTNERS / partner, "ORDERS").apply(order, directory)
    content = document.model_dump(mode="json", exclude_none=True)
    data = make(partner, answer_order(content, "accepted", NOW.date()), directory)
    item = re.compile(rb"LIN\+\d+\+\d*\+([^:']+)")
    assert item.findall(data) == item.findall(ORDERS[partner].read_bytes())


# --- What can't be sent ---------------------------------------------------------------------


def test_a_missing_value_is_named(folder: Path) -> None:
    with pytest.raises(MappingError) as caught:
        segments(folder, "FTX+ACD+++{reason}")
    assert (caught.value.field, caught.value.selector) == ("reason", "FTX+ACD+++{reason}")


def test_an_item_without_a_code_of_the_partner_is_named(directory: Directory) -> None:
    document = response("partner-a")
    document["lines"][1]["sku"] = "NEW-1"
    with pytest.raises(MappingError, match=r"lines\[2\]\.sku: 'NEW-1' is not in products\.csv"):
        make("partner-a", document, directory)


def test_an_invalid_result_is_never_returned(folder: Path, directory: Directory) -> None:
    path = folder / "ordrsp.yaml"
    path.write_text(path.read_text("utf-8").replace("BGM+231", "BGM+ZZZZ"), "utf-8")
    with pytest.raises(InvalidOutput, match="TOO_LONG") as caught:
        make("partner-a", response("partner-a"), directory, folder)
    assert caught.value.issues[0].tag == "BGM"


def test_the_business_rules_count_too(directory: Directory) -> None:
    document = response("partner-a", buyer={"gln": "9521000000019"})
    with pytest.raises(InvalidOutput, match="INVALID_GLN"):
        make("partner-a", document, directory)


def test_a_character_that_the_partner_cannot_read(directory: Directory) -> None:
    document = response("partner-a", "changed", reason="\u6ca1\u6709")
    with pytest.raises(ValueError, match="can't be written in character set UNOC"):
        make("partner-a", document, directory)


@pytest.mark.parametrize("document", [None, {}, {"decision": "perhaps"}])
def test_a_document_that_is_no_order_response(document: Any, directory: Directory) -> None:
    with pytest.raises(ValueError, match="OrderResponse"):
        make("partner-a", document, directory)


# --- Mistakes in a template, found when it is read ------------------------------------------


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ("segments: [", "not valid YAML"),
        ("lines: []", "must contain 'segments:'"),
        ("segments: []", "must be a list"),
        ("segments: [5]", "an entry is a segment"),
        ("segments: [{each: lines}]", "an entry is a segment"),
        ("segments: [{each: number, segments: [UNS+S]}]", "no such list"),
        ("segments: [{each: rows, segments: [UNS+S]}]", "no such list"),
        ("segments: ['BGM+{nummer}']", "OrderResponse has no such field"),
        ("segments: [{each: lines, segments: ['LIN+{price}']}]", "ResponseLine has no such field"),
        ("segments: ['NAD+BY+{buyer.town}']", "no such field"),
        ("segments: ['NAD+BY+{buyer}']", "a list can't be written"),
        ("segments: ['CNT+2:{lines}']", "a list can't be written"),
        ("segments: ['CNT+2:{number|count}']", "only a list can be counted"),
        ("segments: ['DTM+137:{issued}:102']", "needs the filter 'date'"),
        ("segments: ['BGM+231+{number|date}']", "needs the filter 'date'"),
        ("segments: ['BGM+231+{number|upper}']", "no filter or table 'upper'"),
        ("segments: ['BGM+231+{number|products.csv|units.csv}']", "no filter or table 'units.csv'"),
        ("segments: ['BGM+231+{number|codes.csv}']", "codes.csv is missing or empty"),
        ("segments: ['BGM+231+{number']", "a brace isn't closed"),
        ("segments: ['bgm+231']", "starts with its tag"),
        ("segments: ['FTX+ACD+++Note {reason|text}']", "must stand alone"),
        ("segments: [UNS+S]\ntables: {x: 5}", "'tables' must map names to tables"),
    ],
)
def test_mistakes_are_found_at_once(text: str, problem: str, folder: Path) -> None:
    (folder / "ordrsp.yaml").write_text(text, "utf-8")
    with pytest.raises(MappingError, match=re.escape(problem)):
        load_outbound_mapping(folder)


def test_without_a_template_there_is_no_mapping(tmp_path: Path) -> None:
    with pytest.raises(MappingError, match=r"ordrsp\.yaml is missing"):
        load_outbound_mapping(tmp_path)
